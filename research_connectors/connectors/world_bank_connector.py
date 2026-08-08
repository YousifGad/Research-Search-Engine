"""Connector for the World Bank indicator API (https://api.worldbank.org/v2).

The World Bank indicator API answers with a two-element JSON envelope: element
0 is pagination metadata and element 1 is the list of indicator records. Only
World Bank-specific request building, envelope handling, and response mapping
live here; all HTTP mechanics — rate limiting, retries, and backoff — are
inherited from :class:`BaseDatasetConnector`.
"""

from typing import Any, List

from ..base import BaseDatasetConnector
from ..exceptions import NormalizationError, RecordNotFoundError
from ..schema import NormalizedDatasetRecord


class WorldBankConnector(BaseDatasetConnector):
    """Search World Bank indicators and return normalized dataset records."""

    source_name = "world_bank"

    #: Base URL for both indicator search and single-indicator lookups.
    _BASE_URL = "https://api.worldbank.org/v2/indicator"
    #: Canonical human-facing indicator page, formatted with the indicator id.
    _LANDING_URL = "https://data.worldbank.org/indicator/{id}"

    def search_datasets(
        self, query: str, max_results: int = 25
    ) -> List[NormalizedDatasetRecord]:
        """Search World Bank indicators for ``query``.

        The indicator endpoint has no free-text search, so up to
        ``max_results`` indicators are fetched and filtered client-side by a
        case-insensitive match of ``query`` against each indicator name.
        """
        response = self._request_with_rate_limit(
            "GET", self._BASE_URL, params={"format": "json", "per_page": max_results}
        )
        records = self._parse_envelope(response.json())
        needle = query.lower()
        return [
            self._normalize_record(record)
            for record in records
            if needle in (record.get("name") or "").lower()
        ]

    def get_dataset_by_id(self, source_record_id: str) -> NormalizedDatasetRecord:
        """Fetch a single World Bank indicator by its indicator code.

        Raises :class:`RecordNotFoundError` when the response carries no
        indicator record (an empty or absent record list).
        """
        url = f"{self._BASE_URL}/{source_record_id}"
        response = self._request_with_rate_limit(
            "GET", url, params={"format": "json"}
        )
        records = self._parse_envelope(response.json())
        if not records:
            raise RecordNotFoundError(
                f"{self.source_name} record {source_record_id!r} not found"
            )
        return self._normalize_record(records[0])

    def _parse_envelope(self, payload: Any) -> List[dict[str, Any]]:
        """Return the record list from a World Bank envelope response.

        The response is a two-element array whose element 0 is pagination
        metadata and element 1 is the record list. Returns an empty list when
        the record list is absent (e.g. an error envelope with only element 0).
        """
        if isinstance(payload, list) and len(payload) >= 2:
            records = payload[1]
            if isinstance(records, list):
                return records
        return []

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
                    topic["value"] for topic in raw_record.get("topics", [])
                ],
                file_formats=["json"],
                raw_metadata=raw_record,
            )
        except (KeyError, TypeError) as exc:
            raise NormalizationError(
                f"{self.source_name}: could not normalize record: {exc}"
            ) from exc
