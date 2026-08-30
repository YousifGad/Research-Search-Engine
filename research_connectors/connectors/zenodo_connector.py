"""Connector for the Zenodo record API (https://zenodo.org/api/records).

Only Zenodo-specific request building and response mapping live here. All HTTP
mechanics — rate limiting, retries, and backoff — are inherited from
:class:`BaseDatasetConnector`.
"""

from typing import Any, List

from ..base import BaseDatasetConnector
from ..exceptions import APIRequestError, NormalizationError, RecordNotFoundError
from ..schema import NormalizedDatasetRecord


class ZenodoConnector(BaseDatasetConnector):
    """Search Zenodo and return normalized dataset records."""

    source_name = "zenodo"

    #: Base URL for both search and single-record lookups.
    _BASE_URL = "https://zenodo.org/api/records"

    def search_datasets(
        self, query: str, max_results: int = 25
    ) -> List[NormalizedDatasetRecord]:
        """Search Zenodo records of type ``dataset`` for ``query``.

        Zenodo ORs the query terms across all metadata fields, so a record
        matching a single common term still ranks in; ``sort=bestmatch`` is
        sent explicitly so relevance ordering does not depend on the
        server-side default.
        """
        response = self._request_with_rate_limit(
            "GET",
            self._BASE_URL,
            params={
                "q": query,
                "size": max_results,
                "type": "dataset",
                "sort": "bestmatch",
            },
        )
        payload = self._parse_json(response).get("hits", {})
        records = [self._normalize_record(hit) for hit in payload.get("hits", [])]
        total = payload.get("total")
        return self._note_search(
            query,
            records,
            strategy="server",
            matches_before_truncation=total if isinstance(total, int) else None,
            detail="Zenodo ORs query terms across all metadata fields",
        )

    def get_dataset_by_id(self, source_record_id: str) -> NormalizedDatasetRecord:
        """Fetch a single Zenodo record, raising on a missing record."""
        url = f"{self._BASE_URL}/{source_record_id}"
        try:
            response = self._request_with_rate_limit("GET", url)
        except APIRequestError as exc:
            if exc.status_code == 404:
                raise RecordNotFoundError(
                    f"{self.source_name} record {source_record_id!r} not found"
                ) from exc
            raise
        return self._normalize_record(self._parse_json(response))

    def _normalize_record(
        self, raw_record: dict[str, Any]
    ) -> NormalizedDatasetRecord:
        """Map one Zenodo record dict into a :class:`NormalizedDatasetRecord`.

        ``raw_metadata`` holds the untouched record dict and ``license_verified``
        is always ``False``. The license ``id`` is kept as its raw source string
        with no SPDX mapping.
        """
        try:
            metadata = raw_record["metadata"]
            license_info = metadata.get("license") or {}
            return NormalizedDatasetRecord(
                source_name=self.source_name,
                source_record_id=str(raw_record["id"]),
                title=metadata["title"],
                description=metadata.get("description"),
                authors=[
                    creator["name"] for creator in metadata.get("creators", [])
                ],
                doi=raw_record.get("doi"),
                license=license_info.get("id"),
                license_verified=False,
                url=raw_record["links"]["self_html"],
                date_published=metadata.get("publication_date"),
                subjects=list(metadata.get("keywords", [])),
                file_formats=[
                    key.rsplit(".", 1)[1].lower()
                    for file in raw_record.get("files", [])
                    if "." in (key := file.get("key", ""))
                ],
                raw_metadata=raw_record,
            )
        except (KeyError, TypeError) as exc:
            raise NormalizationError(
                f"{self.source_name}: could not normalize record: {exc}"
            ) from exc
