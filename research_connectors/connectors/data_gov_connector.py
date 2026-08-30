"""Connector for data.gov's Catalog API (https://api.gsa.gov/technology/datagov).

data.gov retired its CKAN Action API: every ``/api/3/action/*`` route on
``catalog.data.gov`` now answers 404, so this connector targets the DCAT-US
Catalog API that replaced it rather than :class:`CkanPortalConnector`.

The Catalog API is fronted by api.data.gov and requires an ``api_key``. A
caller supplies one as ``SourceCredentials.token``; without it this falls back
to the public ``DEMO_KEY``, which works but is rate-limited to roughly 30
requests per hour per IP. Only data.gov-specific request building and response
mapping live here; all HTTP mechanics are inherited from
:class:`BaseDatasetConnector`.
"""

from typing import Any, List, Optional

from ..base import BaseDatasetConnector
from ..exceptions import (
    APIRequestError,
    AuthenticationRequiredError,
    NormalizationError,
    RateLimitExceededError,
    RecordNotFoundError,
)
from ..schema import NormalizedDatasetRecord

#: DCAT-US ``accessLevel`` values mapped onto the normalized vocabulary.
_ACCESS_LEVELS = {
    "public": "open",
    "restricted public": "registration_required",
    "non-public": "credentialed",
}


class DataGovConnector(BaseDatasetConnector):
    """Search data.gov's Catalog API and return normalized dataset records."""

    source_name = "data_gov"

    #: Catalog API root; ``/search`` and ``/dataset/{slug}`` hang off it.
    _BASE_URL = "https://api.gsa.gov/technology/datagov/v4"
    #: Public shared key used when the caller supplies no credentials.
    _DEMO_API_KEY = "DEMO_KEY"
    #: Human-facing catalog page, used when a record has no DCAT landing page.
    _LANDING_URL = "https://catalog.data.gov/dataset/{slug}"

    @property
    def _api_key(self) -> str:
        """The caller's API key, or the shared demo key as a fallback."""
        if self.credentials and self.credentials.token:
            return self.credentials.token
        return self._DEMO_API_KEY

    def search_datasets(
        self, query: str, max_results: int = 25
    ) -> List[NormalizedDatasetRecord]:
        """Search the data.gov catalog for ``query``.

        The Catalog API ranks by relevance and ANDs the query terms, so a long
        query narrows hard — an empty list here means the catalog holds no
        dataset carrying every term.
        """
        payload = self._get(
            f"{self._BASE_URL}/search",
            {"q": query, "per_page": max_results, "sort": "relevance"},
        )
        results = payload.get("results") or []
        records = [self._normalize_record(result) for result in results]
        return self._note_search(
            query,
            records,
            strategy="server",
            detail="data.gov Catalog API ANDs query terms",
        )

    def get_dataset_by_id(self, source_record_id: str) -> NormalizedDatasetRecord:
        """Fetch a single dataset by its catalog slug.

        The Catalog API resolves datasets by slug, not by the opaque CKAN
        package id the retired API used. Raises :class:`RecordNotFoundError`
        when the slug is unknown.
        """
        try:
            payload = self._get(f"{self._BASE_URL}/dataset/{source_record_id}", {})
        except APIRequestError as exc:
            if exc.status_code == 404:
                raise RecordNotFoundError(
                    f"{self.source_name} record {source_record_id!r} not found"
                ) from exc
            raise
        results = payload.get("results") or []
        if not results:
            raise RecordNotFoundError(
                f"{self.source_name} record {source_record_id!r} not found"
            )
        return self._normalize_record(results[0])

    def _get(self, url: str, params: dict[str, Any]) -> dict[str, Any]:
        """Make an authenticated Catalog API call and parse its JSON body.

        Translates the gateway's key errors into
        :class:`AuthenticationRequiredError` so a missing or rejected key is
        distinguishable from a genuine request failure, and names the demo key
        when its shared quota is what ran out.
        """
        using_demo_key = self._api_key == self._DEMO_API_KEY
        try:
            response = self._request_with_rate_limit(
                "GET", url, params={**params, "api_key": self._api_key}
            )
        except APIRequestError as exc:
            if exc.status_code in (401, 403):
                raise AuthenticationRequiredError(
                    f"{self.source_name} rejected the api_key "
                    f"({'DEMO_KEY' if using_demo_key else 'supplied key'}); "
                    "pass a valid api.data.gov key as SourceCredentials.token"
                ) from exc
            raise
        except RateLimitExceededError as exc:
            if using_demo_key:
                raise RateLimitExceededError(
                    f"{self.source_name} exhausted the shared DEMO_KEY quota "
                    "(~30 requests/hour per IP); pass your own api.data.gov "
                    "key as SourceCredentials.token to raise it"
                ) from exc
            raise
        payload: dict[str, Any] = self._parse_json(response)
        return payload

    def _normalize_record(
        self, raw_record: dict[str, Any]
    ) -> NormalizedDatasetRecord:
        """Map one Catalog API result into a :class:`NormalizedDatasetRecord`.

        Each result carries both flat convenience fields and the harvested
        DCAT-US document under ``dcat``; the DCAT document is preferred where
        both exist because it is the publisher's own metadata.
        ``raw_metadata`` holds the untouched result and ``license_verified``
        is always ``False``.
        """
        try:
            dcat = raw_record.get("dcat") or {}
            slug = raw_record["slug"]
            organization = raw_record.get("organization") or {}
            contact = dcat.get("contactPoint") or {}
            contact_name = contact.get("fn")
            return NormalizedDatasetRecord(
                source_name=self.source_name,
                source_record_id=slug,
                title=raw_record.get("title") or dcat["title"],
                description=raw_record.get("description") or dcat.get("description"),
                authors=[contact_name] if contact_name else [],
                doi=None,
                license=dcat.get("license"),
                license_verified=False,
                url=dcat.get("landingPage") or self._LANDING_URL.format(slug=slug),
                date_published=dcat.get("issued") or dcat.get("modified"),
                subjects=list(raw_record.get("keyword") or dcat.get("keyword") or []),
                file_formats=self._file_formats(dcat),
                raw_metadata=raw_record,
                access_level=_ACCESS_LEVELS.get(
                    str(dcat.get("accessLevel", "public")).lower(), "open"
                ),
                spatial_coverage=self._spatial(dcat),
                temporal_coverage=dcat.get("temporal"),
                publishing_agency=(
                    organization.get("name")
                    or raw_record.get("publisher")
                    or (dcat.get("publisher") or {}).get("name")
                ),
            )
        except (KeyError, TypeError) as exc:
            raise NormalizationError(
                f"{self.source_name}: could not normalize record: {exc}"
            ) from exc

    def _file_formats(self, dcat: dict[str, Any]) -> List[str]:
        """Collect distinct distribution formats from a DCAT document."""
        formats: List[str] = []
        for distribution in dcat.get("distribution") or []:
            if not isinstance(distribution, dict):
                continue
            value = distribution.get("format") or distribution.get("mediaType")
            if not value:
                continue
            normalized = str(value).lower()
            if normalized not in formats:
                formats.append(normalized)
        return formats

    def _spatial(self, dcat: dict[str, Any]) -> Optional[str]:
        """Return the DCAT ``spatial`` value as a string when present."""
        spatial = dcat.get("spatial")
        return str(spatial) if spatial else None
