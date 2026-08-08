"""Connector for the Harvard Dataverse APIs (https://dataverse.harvard.edu).

Only Harvard-Dataverse-specific request building and response mapping live
here. All HTTP mechanics — rate limiting, retries, and backoff — are inherited
from :class:`BaseDatasetConnector`.
"""

from typing import Any, List

from ..base import BaseDatasetConnector
from ..exceptions import APIRequestError, NormalizationError, RecordNotFoundError
from ..schema import NormalizedDatasetRecord


class HarvardDataverseConnector(BaseDatasetConnector):
    """Search Harvard Dataverse and return normalized dataset records."""

    source_name = "harvard_dataverse"

    #: Search endpoint; results live under ``data.items``.
    _SEARCH_URL = "https://dataverse.harvard.edu/api/search"
    #: Single-dataset endpoint; the record lives under ``data``.
    _DATASET_URL = "https://dataverse.harvard.edu/api/datasets/:persistentId"

    def search_datasets(
        self, query: str, max_results: int = 25
    ) -> List[NormalizedDatasetRecord]:
        """Search Harvard Dataverse datasets for ``query``."""
        response = self._request_with_rate_limit(
            "GET",
            self._SEARCH_URL,
            params={"q": query, "type": "dataset", "per_page": max_results},
        )
        items = response.json().get("data", {}).get("items", [])
        return [self._normalize_record(item) for item in items]

    def get_dataset_by_id(self, source_record_id: str) -> NormalizedDatasetRecord:
        """Fetch a single dataset by its persistent identifier.

        ``source_record_id`` is the Dataverse ``persistentId`` (e.g. a DOI).
        Raises :class:`RecordNotFoundError` when the source returns a 404.
        """
        try:
            response = self._request_with_rate_limit(
                "GET",
                self._DATASET_URL,
                params={"persistentId": source_record_id},
            )
        except APIRequestError as exc:
            if exc.status_code == 404:
                raise RecordNotFoundError(
                    f"{self.source_name} record {source_record_id!r} not found"
                ) from exc
            raise
        return self._normalize_record(response.json()["data"])

    def _normalize_record(
        self, raw_record: dict[str, Any]
    ) -> NormalizedDatasetRecord:
        """Map one Harvard Dataverse record dict into a NormalizedDatasetRecord.

        The ``global_id`` supplies both ``source_record_id`` and ``doi`` as its
        raw source string. ``raw_metadata`` holds the untouched record dict and
        ``license_verified`` is always ``False``.
        """
        try:
            global_id = raw_record["global_id"]
            return NormalizedDatasetRecord(
                source_name=self.source_name,
                source_record_id=global_id,
                title=raw_record["name"],
                description=raw_record.get("description"),
                authors=list(raw_record.get("authors", [])),
                doi=global_id,
                license=None,
                license_verified=False,
                url=raw_record["url"],
                date_published=raw_record.get("published_at"),
                subjects=list(raw_record.get("subjects", [])),
                file_formats=list(raw_record.get("fileFormats", [])),
                raw_metadata=raw_record,
            )
        except (KeyError, TypeError) as exc:
            raise NormalizationError(
                f"{self.source_name}: could not normalize record: {exc}"
            ) from exc
