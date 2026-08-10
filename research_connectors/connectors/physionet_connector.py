"""Connector for PhysioNet's published projects API
(https://physionet.org/api/v1/projects/published/).

Restricted-tier projects require a signed Data Use Agreement that no
credentials object can satisfy programmatically, so they are surfaced (not
hidden) in search but blocked at :meth:`get_dataset_by_id`. Only
PhysioNet-specific request building and response mapping live here; all HTTP
mechanics — rate limiting, retries, and backoff — are inherited from
:class:`BaseDatasetConnector`.
"""

from typing import Any, List

from ..base import BaseDatasetConnector
from ..exceptions import (
    APIRequestError,
    AccessRestrictedError,
    NormalizationError,
    RecordNotFoundError,
)
from ..schema import NormalizedDatasetRecord


class PhysioNetConnector(BaseDatasetConnector):
    """Search PhysioNet projects and return normalized dataset records."""

    source_name = "physionet"

    #: Base URL for both project search and single-project lookups.
    _BASE_URL = "https://physionet.org/api/v1/projects/published/"

    def search_datasets(
        self, query: str, max_results: int = 25
    ) -> List[NormalizedDatasetRecord]:
        """Search PhysioNet projects for ``query``.

        The endpoint returns the full published-project list, so it is
        filtered client-side by a case-insensitive match of ``query`` against
        each project's title (mirroring the world_bank/eurostat precedent).
        Both open- and restricted-tier projects are included unfiltered;
        restricted projects are only flagged via ``access_level``, never
        excluded here.
        """
        response = self._request_with_rate_limit(
            "GET", self._BASE_URL, params={"q": query}
        )
        projects = response.json()
        needle = query.lower()
        matches = [
            project
            for project in projects
            if needle in (project.get("title") or "").lower()
        ]
        return [self._normalize_record(project) for project in matches[:max_results]]

    def get_dataset_by_id(self, source_record_id: str) -> NormalizedDatasetRecord:
        """Fetch a single PhysioNet project by its slug.

        Raises :class:`RecordNotFoundError` on a 404. Raises
        :class:`AccessRestrictedError` when the project is restricted-tier,
        since that access level requires a signed Data Use Agreement that no
        credentials object can satisfy.
        """
        url = f"{self._BASE_URL}{source_record_id}/"
        try:
            response = self._request_with_rate_limit("GET", url)
        except APIRequestError as exc:
            if exc.status_code == 404:
                raise RecordNotFoundError(
                    f"{self.source_name} record {source_record_id!r} not found"
                ) from exc
            raise
        raw_record = response.json()
        if raw_record.get("is_restricted"):
            raise AccessRestrictedError(
                f"{self.source_name} record {source_record_id!r} is "
                "restricted-tier and requires a signed Data Use Agreement"
            )
        return self._normalize_record(raw_record)

    def _normalize_record(
        self, raw_record: dict[str, Any]
    ) -> NormalizedDatasetRecord:
        """Map one PhysioNet project dict into a :class:`NormalizedDatasetRecord`.

        ``raw_metadata`` holds the untouched project dict and
        ``license_verified`` is always ``False``, even though ``license.slug``
        looks structured — license verification is deferred to a downstream
        step, not decided at the connector layer. ``access_level`` is
        ``'credentialed'`` when ``is_restricted`` is true, else ``'open'``.
        """
        try:
            slug = raw_record["slug"]
            version = raw_record.get("version")
            url = (
                f"https://physionet.org/content/{slug}/{version}/"
                if version
                else f"https://physionet.org/content/{slug}/"
            )
            authors_raw = raw_record.get("authors")
            authors = (
                [author.strip() for author in authors_raw.split(",")]
                if authors_raw
                else []
            )
            license_info = raw_record.get("license") or {}
            return NormalizedDatasetRecord(
                source_name=self.source_name,
                source_record_id=slug,
                title=raw_record["title"],
                description=raw_record.get("abstract"),
                authors=authors,
                doi=raw_record.get("doi"),
                license=license_info.get("slug") or license_info.get("name"),
                license_verified=False,
                url=url,
                date_published=raw_record.get("publish_datetime"),
                subjects=list(raw_record.get("keywords", [])),
                file_formats=[],
                raw_metadata=raw_record,
                access_level=(
                    "credentialed" if raw_record.get("is_restricted") else "open"
                ),
            )
        except (KeyError, TypeError) as exc:
            raise NormalizationError(
                f"{self.source_name}: could not normalize record: {exc}"
            ) from exc
