"""Connector for the OpenML JSON API (https://www.openml.org/api/v1/json/data).

Only OpenML-specific request building and response mapping live here. All HTTP
mechanics — rate limiting, retries, and backoff — are inherited from
:class:`BaseDatasetConnector`.
"""

from typing import Any, List

from ..base import BaseDatasetConnector
from ..exceptions import APIRequestError, NormalizationError, RecordNotFoundError
from ..schema import NormalizedDatasetRecord


class OpenMlConnector(BaseDatasetConnector):
    """Search OpenML datasets and return normalized dataset records."""

    source_name = "openml"

    #: Search endpoint, returns a list of dataset summaries.
    _SEARCH_URL = "https://www.openml.org/api/v1/json/data/list"
    #: Single-dataset description endpoint, base URL without the trailing id.
    _DESCRIPTION_URL = "https://www.openml.org/api/v1/json/data"

    def search_datasets(
        self, query: str, max_results: int = 25
    ) -> List[NormalizedDatasetRecord]:
        """Search OpenML datasets matching ``query`` by name."""
        response = self._request_with_rate_limit(
            "GET", self._SEARCH_URL, params={"data_name": query}
        )
        datasets = response.json()["data"]["dataset"]
        return [self._normalize_record(ds) for ds in datasets[:max_results]]

    def get_dataset_by_id(self, source_record_id: str) -> NormalizedDatasetRecord:
        """Fetch a single OpenML dataset, raising on a missing record.

        Unwraps ``data_set_description`` from the response envelope before
        normalizing, so :meth:`_normalize_record` sees one input shape for
        both the search and get-by-id paths.
        """
        url = f"{self._DESCRIPTION_URL}/{source_record_id}"
        try:
            response = self._request_with_rate_limit("GET", url)
        except APIRequestError as exc:
            if exc.status_code == 404:
                raise RecordNotFoundError(
                    f"{self.source_name} record {source_record_id!r} not found"
                ) from exc
            raise
        raw_record = response.json()["data_set_description"]
        return self._normalize_record(raw_record)

    def _normalize_record(
        self, raw_record: dict[str, Any]
    ) -> NormalizedDatasetRecord:
        """Map one OpenML dataset dict into a :class:`NormalizedDatasetRecord`.

        ``raw_metadata`` holds the untouched dict and ``license_verified`` is
        always ``False`` — OpenML licenses are user-supplied and frequently
        missing or wrong. ``doi`` is always ``None`` since OpenML does not
        assign DOIs. Search-list items key the dataset id as ``did`` while the
        single-dataset description keys it as ``id``, so both are checked.
        """
        try:
            record_id = str(raw_record.get("id") or raw_record.get("did"))
            creator = raw_record.get("creator")
            authors = (
                [name.strip() for name in creator.split(",")] if creator else []
            )
            return NormalizedDatasetRecord(
                source_name=self.source_name,
                source_record_id=record_id,
                title=raw_record["name"],
                description=raw_record.get("description"),
                authors=authors,
                doi=None,
                license=raw_record.get("licence"),
                license_verified=False,
                url=f"https://www.openml.org/d/{record_id}",
                date_published=raw_record.get("upload_date"),
                subjects=list(raw_record.get("tags", [])),
                file_formats=[raw_record["format"].lower()],
                raw_metadata=raw_record,
            )
        except (KeyError, TypeError) as exc:
            raise NormalizationError(
                f"{self.source_name}: could not normalize record: {exc}"
            ) from exc
