"""Shared connector for any Socrata-backed open data portal.

Only Socrata's Discovery API request building and response mapping live
here. All HTTP mechanics — rate limiting, retries, and backoff — are
inherited from :class:`BaseDatasetConnector`. Subclasses set
:attr:`source_name`, :attr:`portal_base_url`, and optionally
:attr:`app_token`; see e.g. ``CdcDataConnector``.
"""

from typing import Any, Callable, List, Optional
from urllib.parse import urlsplit

from .base import BaseDatasetConnector
from .credentials import SourceCredentials
from .exceptions import NormalizationError, RecordNotFoundError
from .rate_limiter import RateLimiter
from .schema import NormalizedDatasetRecord

_DISCOVERY_URL = "https://api.us.socrata.com/api/catalog/v1"


class SocrataPortalConnector(BaseDatasetConnector):
    """Search a Socrata portal's Discovery API and return normalized records."""

    #: Root URL of the portal, e.g. ``"https://data.cdc.gov"``. Set by subclasses.
    portal_base_url: str
    #: Optional Socrata app token. A subclass may hardcode a default; a caller
    #: may also supply one via ``credentials.app_token``, which takes priority.
    app_token: Optional[str] = None

    def __init__(
        self,
        rate_limiter: Optional[RateLimiter] = None,
        timeout_seconds: int = 30,
        *,
        sleep_func: Optional[Callable[[float], None]] = None,
        credentials: Optional[SourceCredentials] = None,
    ) -> None:
        # Only forward sleep_func when the caller supplied one, so the base
        # class's own default sleep implementation stays defined in one place.
        base_kwargs: dict[str, Any] = {"credentials": credentials}
        if sleep_func is not None:
            base_kwargs["sleep_func"] = sleep_func
        super().__init__(rate_limiter, timeout_seconds, **base_kwargs)
        self._app_token = (
            credentials.app_token
            if credentials and credentials.app_token
            else self.app_token
        )
        if rate_limiter is None and self._app_token:
            self.rate_limiter = RateLimiter(120)

    def search_datasets(
        self, query: str, max_results: int = 25
    ) -> List[NormalizedDatasetRecord]:
        """Search the portal's Discovery API for ``query``.

        Socrata's Discovery API ORs the query terms and ranks by relevance, so
        a long query widens rather than narrows the result set.
        """
        results = self._discover(
            {"domains": self._domain, "q": query, "limit": max_results}
        )
        records = [self._normalize_record(item) for item in results]
        return self._note_search(
            query,
            records,
            strategy="server",
            detail="Socrata Discovery ORs query terms and ranks by relevance",
        )

    def get_dataset_by_id(self, source_record_id: str) -> NormalizedDatasetRecord:
        """Fetch a single dataset, raising when the Discovery API returns none."""
        results = self._discover({"domains": self._domain, "ids": source_record_id})
        if not results:
            raise RecordNotFoundError(
                f"{self.source_name} record {source_record_id!r} not found"
            )
        return self._normalize_record(results[0])

    @property
    def _domain(self) -> Optional[str]:
        return urlsplit(self.portal_base_url).hostname

    def _discover(self, params: dict[str, Any]) -> List[dict[str, Any]]:
        kwargs: dict[str, Any] = {"params": params}
        if self._app_token:
            kwargs["headers"] = {"X-App-Token": self._app_token}
        response = self._request_with_rate_limit("GET", _DISCOVERY_URL, **kwargs)
        results: List[dict[str, Any]] = self._parse_json(response)["results"]
        return results

    def _normalize_record(
        self, raw_record: dict[str, Any]
    ) -> NormalizedDatasetRecord:
        """Map one Discovery API ``results[]`` item into a normalized record.

        ``raw_metadata`` holds the untouched ``results[]`` item, ``doi`` is
        always ``None``, ``license_verified`` is always ``False``, and
        ``access_level`` is always ``"open"`` (Socrata's unauthenticated tier
        is full search; only the rate limit differs).
        """
        try:
            resource = raw_record["resource"]
            attribution = resource.get("attribution")
            classification = raw_record.get("classification") or {}
            metadata = raw_record.get("metadata") or {}
            return NormalizedDatasetRecord(
                source_name=self.source_name,
                source_record_id=resource["id"],
                title=resource["name"],
                description=resource.get("description"),
                authors=[attribution] if attribution else [],
                doi=None,
                license=metadata.get("license"),
                license_verified=False,
                url=raw_record["link"],
                date_published=resource.get("createdAt"),
                subjects=classification.get("domain_tags", []),
                file_formats=["csv", "json"],
                raw_metadata=raw_record,
                access_level="open",
            )
        except (KeyError, TypeError) as exc:
            raise NormalizationError(
                f"{self.source_name}: could not normalize record: {exc}"
            ) from exc
