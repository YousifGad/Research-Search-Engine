"""One search across every connector at once.

A connector knows a single source. :class:`DatasetAggregator` fans a query out
to all of them, keeps each source's diagnostics and failures separate, and
merges the surviving records into one list. It adds no HTTP logic of its own —
every request still goes through the connector that owns it, and therefore
through :class:`BaseDatasetConnector`'s rate limiter and retry policy.

Aggregation here means collection, not reconciliation: records from different
sources are interleaved but never merged or deduplicated, since cross-source
dedup needs identity resolution this layer has no basis to perform.
"""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Dict, List, Mapping, Optional, Sequence

from .base import BaseDatasetConnector
from .connectors import (
    CdcDataConnector,
    DataGovConnector,
    EurostatConnector,
    HarvardDataverseConnector,
    NasaEarthdataConnector,
    OpenMlConnector,
    PhysioNetConnector,
    Re3dataConnector,
    WorldBankConnector,
    ZenodoConnector,
)
from .credentials import SourceCredentials
from .diagnostics import SearchDiagnostics
from .exceptions import ConnectorError
from .schema import NormalizedDatasetRecord

#: Every connector class in the package, in the order a fan-out searches them.
DEFAULT_CONNECTOR_CLASSES: tuple[type[BaseDatasetConnector], ...] = (
    ZenodoConnector,
    HarvardDataverseConnector,
    DataGovConnector,
    CdcDataConnector,
    PhysioNetConnector,
    Re3dataConnector,
    NasaEarthdataConnector,
    OpenMlConnector,
    EurostatConnector,
    WorldBankConnector,
)


@dataclass(frozen=True)
class SourceOutcome:
    """What one source contributed to an aggregated search.

    Exactly one of ``diagnostics`` and ``error`` is set: a source either
    answered — possibly with zero records, for a reason ``diagnostics``
    explains — or it failed.
    """

    source_name: str
    records: List[NormalizedDatasetRecord] = field(default_factory=list)
    diagnostics: Optional[SearchDiagnostics] = None
    error: Optional[ConnectorError] = None

    @property
    def failed(self) -> bool:
        """Whether the source raised instead of answering."""
        return self.error is not None

    def explain(self) -> str:
        """A one-line summary of what this source did."""
        if self.error is not None:
            return f"failed: {type(self.error).__name__}: {self.error}"
        if self.diagnostics is not None:
            return self.diagnostics.explain()
        return "no diagnostics recorded"


@dataclass(frozen=True)
class AggregatedSearch:
    """The result of one query fanned out across every source."""

    query: str
    records: List[NormalizedDatasetRecord]
    by_source: Dict[str, SourceOutcome]

    @property
    def succeeded(self) -> List[SourceOutcome]:
        """Sources that answered, whether or not they had anything to say."""
        return [outcome for outcome in self.by_source.values() if not outcome.failed]

    @property
    def failed(self) -> List[SourceOutcome]:
        """Sources that raised."""
        return [outcome for outcome in self.by_source.values() if outcome.failed]

    @property
    def sources_with_records(self) -> List[SourceOutcome]:
        """Sources that returned at least one record."""
        return [outcome for outcome in self.by_source.values() if outcome.records]

    def summary(self) -> str:
        """A one-line count of records, contributing sources, and failures."""
        return (
            f"{len(self.records)} records from "
            f"{len(self.sources_with_records)}/{len(self.by_source)} sources"
            f" ({len(self.failed)} failed)"
        )


class DatasetAggregator:
    """Search every configured connector with one query.

    ``connectors`` defaults to one instance of each connector in the package.
    Searches run concurrently — one thread per source, since the work is
    almost entirely waiting on HTTP — which is safe because each connector
    owns its own session and rate limiter. Pass ``max_workers=1`` for
    deterministic serial execution, which is also what a caller must do if it
    shares one :class:`RateLimiter` instance across connectors.
    """

    def __init__(
        self,
        connectors: Optional[Sequence[BaseDatasetConnector]] = None,
        *,
        credentials: Optional[Mapping[str, SourceCredentials]] = None,
        max_workers: int = 8,
    ) -> None:
        self.connectors = list(
            connectors
            if connectors is not None
            else self._default_connectors(credentials or {})
        )
        self.max_workers = max_workers

    def search(self, query: str, max_results: int = 25) -> AggregatedSearch:
        """Search every connector for ``query`` and collect the results.

        ``max_results`` is per source, not a total: each connector is asked
        for up to that many records. A source that raises a
        :class:`ConnectorError` is recorded in the result rather than
        aborting the whole search — one dead API should not cost the caller
        the other nine. Anything that is not a ``ConnectorError`` is a bug
        rather than a source failure, and propagates.
        """
        outcomes = self._run(query, max_results)
        return AggregatedSearch(
            query=query,
            records=self._interleave([outcome.records for outcome in outcomes]),
            by_source={outcome.source_name: outcome for outcome in outcomes},
        )

    def get_dataset_by_id(
        self, source_name: str, source_record_id: str
    ) -> NormalizedDatasetRecord:
        """Fetch one record from the named source.

        Aggregated records carry the ``source_name`` that produced them, so a
        caller can route a detail lookup back to the right connector without
        holding on to it.
        """
        return self.connector_for(source_name).get_dataset_by_id(source_record_id)

    def connector_for(self, source_name: str) -> BaseDatasetConnector:
        """Return the connector for ``source_name``, or raise ``KeyError``."""
        for connector in self.connectors:
            if connector.source_name == source_name:
                return connector
        raise KeyError(f"no connector configured for source {source_name!r}")

    def _default_connectors(
        self, credentials: Mapping[str, SourceCredentials]
    ) -> List[BaseDatasetConnector]:
        """Build one connector per class, passing any credentials it was given."""
        return [
            connector_class(credentials=credentials.get(connector_class.source_name))
            for connector_class in DEFAULT_CONNECTOR_CLASSES
        ]

    def _run(self, query: str, max_results: int) -> List[SourceOutcome]:
        """Search every connector, preserving configured order in the output."""
        if self.max_workers <= 1:
            return [
                self._search_one(connector, query, max_results)
                for connector in self.connectors
            ]
        with ThreadPoolExecutor(max_workers=self.max_workers) as pool:
            return list(
                pool.map(
                    lambda connector: self._search_one(connector, query, max_results),
                    self.connectors,
                )
            )

    def _search_one(
        self, connector: BaseDatasetConnector, query: str, max_results: int
    ) -> SourceOutcome:
        """Search one connector, turning a source failure into an outcome."""
        try:
            result = connector.search_with_diagnostics(query, max_results)
        except ConnectorError as exc:
            return SourceOutcome(source_name=connector.source_name, error=exc)
        return SourceOutcome(
            source_name=connector.source_name,
            records=result.records,
            diagnostics=result.diagnostics,
        )

    def _interleave(
        self, per_source: Sequence[List[NormalizedDatasetRecord]]
    ) -> List[NormalizedDatasetRecord]:
        """Round-robin the per-source lists into one.

        Sources rank their own results but there is no cross-source relevance
        score to merge on, so taking one record from each source in turn keeps
        a single prolific source from owning the head of the list.
        """
        merged: List[NormalizedDatasetRecord] = []
        for rank in range(max((len(records) for records in per_source), default=0)):
            for records in per_source:
                if rank < len(records):
                    merged.append(records[rank])
        return merged
