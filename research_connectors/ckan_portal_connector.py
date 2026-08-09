"""Shared connector for any CKAN-backed open data portal.

Only CKAN's Action API request building and response mapping live here. All
HTTP mechanics — rate limiting, retries, and backoff — are inherited from
:class:`BaseDatasetConnector`. Subclasses set :attr:`source_name` and
:attr:`portal_base_url` only; see e.g. ``DataGovConnector``.
"""

from typing import Any, List

from .base import BaseDatasetConnector
from .exceptions import APIRequestError, NormalizationError, RecordNotFoundError
from .schema import NormalizedDatasetRecord


class CkanPortalConnector(BaseDatasetConnector):
    """Search a CKAN portal's Action API and return normalized records."""

    #: Root URL of the portal, e.g. ``"https://catalog.data.gov"``. Set by subclasses.
    portal_base_url: str

    def search_datasets(
        self, query: str, max_results: int = 25
    ) -> List[NormalizedDatasetRecord]:
        """Search the portal's ``package_search`` action for ``query``."""
        response = self._request_with_rate_limit(
            "GET",
            f"{self.portal_base_url}/api/3/action/package_search",
            params={"q": query, "rows": max_results},
        )
        results = response.json()["result"]["results"]
        return [self._normalize_record(package) for package in results]

    def get_dataset_by_id(self, source_record_id: str) -> NormalizedDatasetRecord:
        """Fetch a single package, raising on a missing or failed lookup."""
        try:
            response = self._request_with_rate_limit(
                "GET",
                f"{self.portal_base_url}/api/3/action/package_show",
                params={"id": source_record_id},
            )
        except APIRequestError as exc:
            if exc.status_code == 404:
                raise RecordNotFoundError(
                    f"{self.source_name} record {source_record_id!r} not found"
                ) from exc
            raise
        payload = response.json()
        if not payload.get("success", False):
            raise RecordNotFoundError(
                f"{self.source_name} record {source_record_id!r} not found"
            )
        return self._normalize_record(payload["result"])

    def _normalize_record(
        self, raw_record: dict[str, Any]
    ) -> NormalizedDatasetRecord:
        """Map one CKAN package dict into a :class:`NormalizedDatasetRecord`.

        ``raw_metadata`` holds the untouched package dict, ``doi`` is always
        ``None``, ``license_verified`` is always ``False``, and ``access_level``
        is always ``"open"`` (CKAN portals in Phase 2 scope are fully open).
        """
        try:
            author = raw_record.get("author")
            formats: List[str] = []
            for resource in raw_record.get("resources", []):
                fmt = resource.get("format")
                if fmt:
                    fmt = fmt.lower()
                    if fmt not in formats:
                        formats.append(fmt)
            organization = raw_record.get("organization") or {}
            return NormalizedDatasetRecord(
                source_name=self.source_name,
                source_record_id=raw_record["id"],
                title=raw_record["title"],
                description=raw_record.get("notes"),
                authors=[author] if author else [],
                doi=None,
                license=raw_record.get("license_id"),
                license_verified=False,
                url=f"{self.portal_base_url}/dataset/{raw_record['name']}",
                date_published=raw_record.get("metadata_created"),
                subjects=[tag["name"] for tag in raw_record.get("tags", [])],
                file_formats=formats,
                raw_metadata=raw_record,
                access_level="open",
                publishing_agency=organization.get("title"),
            )
        except (KeyError, TypeError) as exc:
            raise NormalizationError(
                f"{self.source_name}: could not normalize record: {exc}"
            ) from exc
