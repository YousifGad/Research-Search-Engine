"""Why a search returned what it returned.

An empty result list is ambiguous on its own: the source may have run the
query and found nothing, may have rejected the query's shape entirely, or the
connector may have filtered a corpus client-side and either matched nothing or
never scanned far enough to reach a match. :class:`SearchOutcome` names those
cases apart, and every connector records one on each search.
"""

from dataclasses import dataclass
from enum import Enum
from typing import List, Literal, Optional

from .schema import NormalizedDatasetRecord

#: Where the query was actually evaluated. ``"server"`` means the source ran
#: the search; ``"client"`` means the connector fetched a corpus and filtered
#: it locally because the source has no free-text search.
FilterStrategy = Literal["server", "client"]


class SearchOutcome(str, Enum):
    """The reason a search produced the record count it did."""

    #: At least one record was returned.
    RESULTS = "results"
    #: The source ran the search and returned an empty result list. For sources
    #: that AND every query term this is the usual answer to a long query.
    SOURCE_RETURNED_EMPTY = "source_returned_empty"
    #: The source rejected the query out of band rather than returning an empty
    #: list — e.g. OpenML answers an unmatched ``data_name`` with HTTP 412.
    #: Without this, such a response is indistinguishable from a real error.
    SOURCE_REPORTED_NO_MATCH = "source_reported_no_match"
    #: The whole available corpus was scanned client-side and nothing matched.
    #: Widening the scan window would not help; the query is the problem.
    FILTERED_OUT_LOCALLY = "filtered_out_locally"
    #: Nothing matched client-side, but only part of the corpus was scanned, so
    #: a match may exist beyond the window. Distinct from
    #: :attr:`FILTERED_OUT_LOCALLY` precisely because the fix is different.
    SCAN_WINDOW_TOO_SMALL = "scan_window_too_small"


@dataclass(frozen=True, kw_only=True)
class SearchDiagnostics:
    """What happened during one :meth:`search_datasets` call.

    ``candidates_scanned`` and ``corpus_size`` are only populated for
    client-side filtering; for server-side search the source does not report
    how much it looked at. ``partial_matches`` counts candidates that matched
    at least one query term but fell below the match threshold, which
    distinguishes "the corpus has nothing like this" from "the threshold was
    too strict".
    """

    source_name: str
    query: str
    outcome: SearchOutcome
    strategy: FilterStrategy
    records_returned: int
    candidates_scanned: Optional[int] = None
    corpus_size: Optional[int] = None
    matches_before_truncation: Optional[int] = None
    partial_matches: Optional[int] = None
    detail: str = ""

    @property
    def scanned_whole_corpus(self) -> Optional[bool]:
        """Whether the scan window covered everything the source offers.

        ``None`` when unknown — either the search ran server-side or the source
        does not report a corpus size.
        """
        if self.candidates_scanned is None or self.corpus_size is None:
            return None
        return self.candidates_scanned >= self.corpus_size

    def explain(self) -> str:
        """A one-line human-readable summary for logs and exploration output."""
        parts = [f"{self.outcome.value} ({self.strategy}-side)"]
        if self.records_returned:
            parts.append(f"{self.records_returned} returned")
        if self.matches_before_truncation is not None:
            parts.append(f"{self.matches_before_truncation} matched")
        if self.partial_matches:
            parts.append(f"{self.partial_matches} partial")
        if self.candidates_scanned is not None:
            window = f"scanned {self.candidates_scanned}"
            if self.corpus_size is not None:
                window += f"/{self.corpus_size}"
            parts.append(window)
        if self.detail:
            parts.append(self.detail)
        return "; ".join(parts)


@dataclass(frozen=True)
class SearchResult:
    """Records plus the diagnostics explaining them.

    Returned by :meth:`BaseDatasetConnector.search_with_diagnostics` for
    callers that need to tell an empty result apart from a failed one.
    """

    records: List[NormalizedDatasetRecord]
    diagnostics: SearchDiagnostics
