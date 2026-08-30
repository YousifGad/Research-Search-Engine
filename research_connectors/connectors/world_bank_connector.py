"""Connector for the World Bank indicator API (https://api.worldbank.org/v2).

The World Bank indicator API answers with a two-element JSON envelope: element
0 is pagination metadata and element 1 is the list of indicator records. Only
World Bank-specific request building, envelope handling, and response mapping
live here; all HTTP mechanics — rate limiting, retries, and backoff — are
inherited from :class:`BaseDatasetConnector`.
"""

from typing import Any, List, Tuple

from ..base import BaseDatasetConnector
from ..exceptions import NormalizationError, RecordNotFoundError
from ..query import joined_text, search_candidates
from ..schema import NormalizedDatasetRecord


class WorldBankConnector(BaseDatasetConnector):
    """Search World Bank indicators and return normalized dataset records."""

    source_name = "world_bank"

    #: Base URL for both indicator search and single-indicator lookups.
    _BASE_URL = "https://api.worldbank.org/v2/indicator"
    #: Canonical human-facing indicator page, formatted with the indicator id.
    _LANDING_URL = "https://data.worldbank.org/indicator/{id}"
    #: Indicators fetched per search. The catalogue runs to roughly 30,000
    #: indicators and the API caps a page at 20,000, so one page cannot cover
    #: it; ``search_datasets`` reports the shortfall rather than hiding it.
    #: This is deliberately independent of ``max_results`` — the size of the
    #: window searched must not depend on how many results a caller wants.
    _SCAN_PAGE_SIZE = 20000

    def search_datasets(
        self, query: str, max_results: int = 25
    ) -> List[NormalizedDatasetRecord]:
        """Search World Bank indicators for ``query``.

        The indicator endpoint has no free-text search, so a wide page of
        indicators is fetched and ranked client-side on how many query terms
        each indicator name and description carries.
        """
        response = self._request_with_rate_limit(
            "GET",
            self._BASE_URL,
            params={"format": "json", "per_page": self._SCAN_PAGE_SIZE},
        )
        indicators, corpus_size = self._parse_envelope(self._parse_json(response))
        found = search_candidates(
            indicators,
            query,
            lambda indicator: joined_text(
                indicator.get("name"), indicator.get("sourceNote")
            ),
            max_results=max_results,
        )
        records = [self._normalize_record(record) for record in found.ranked]
        return self._note_search(
            query,
            records,
            strategy="client",
            candidates_scanned=found.scanned,
            corpus_size=corpus_size,
            matches_before_truncation=found.matches,
            partial_matches=found.partial_matches,
            detail=f"terms={found.terms}",
        )

    def get_dataset_by_id(self, source_record_id: str) -> NormalizedDatasetRecord:
        """Fetch a single World Bank indicator by its indicator code.

        Raises :class:`RecordNotFoundError` when the response carries no
        indicator record (an empty or absent record list).
        """
        url = f"{self._BASE_URL}/{source_record_id}"
        response = self._request_with_rate_limit(
            "GET", url, params={"format": "json"}
        )
        records, _ = self._parse_envelope(self._parse_json(response))
        if not records:
            raise RecordNotFoundError(
                f"{self.source_name} record {source_record_id!r} not found"
            )
        return self._normalize_record(records[0])

    def _parse_envelope(self, payload: Any) -> Tuple[List[dict[str, Any]], int]:
        """Return the record list and the catalogue total from an envelope.

        The response is a two-element array whose element 0 is pagination
        metadata — including ``total``, the full catalogue size, which is what
        tells a caller whether one page covered everything — and element 1 is
        the record list. Returns an empty list when the record list is absent
        (e.g. an error envelope with only element 0).
        """
        if isinstance(payload, list) and len(payload) >= 2:
            records = payload[1]
            if isinstance(records, list):
                metadata = payload[0] if isinstance(payload[0], dict) else {}
                total = metadata.get("total")
                return records, int(total) if total is not None else len(records)
        return [], 0

    def _normalize_record(
        self, raw_record: dict[str, Any]
    ) -> NormalizedDatasetRecord:
        """Map one World Bank indicator dict into a NormalizedDatasetRecord.

        ``raw_metadata`` holds the untouched record dict and ``license_verified``
        is always ``False``. The originating ``source.value`` becomes a
        single-element author list, and ``file_formats`` is always ``['json']``.
        """
        try:
            return NormalizedDatasetRecord(
                source_name=self.source_name,
                source_record_id=raw_record["id"],
                title=raw_record["name"],
                description=raw_record.get("sourceNote"),
                authors=[raw_record["source"]["value"]],
                doi=None,
                license=None,
                license_verified=False,
                url=self._LANDING_URL.format(id=raw_record["id"]),
                date_published=None,
                subjects=[
                    topic["value"]
                    for topic in raw_record.get("topics", [])
                    if "value" in topic
                ],
                file_formats=["json"],
                raw_metadata=raw_record,
            )
        except (KeyError, TypeError) as exc:
            raise NormalizationError(
                f"{self.source_name}: could not normalize record: {exc}"
            ) from exc
