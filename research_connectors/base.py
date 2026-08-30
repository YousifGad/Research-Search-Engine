"""The abstract base class shared by every dataset connector.

All HTTP mechanics — rate limiting, retries, and exponential backoff — live
here so no connector implements its own. Subclasses only set
:attr:`source_name`, build source-specific requests, and normalize responses
into :class:`NormalizedDatasetRecord`.
"""

import time
from abc import ABC, abstractmethod
from typing import Any, Callable, List, Optional

import requests

from .credentials import SourceCredentials
from .diagnostics import (
    FilterStrategy,
    SearchDiagnostics,
    SearchOutcome,
    SearchResult,
)
from .exceptions import APIRequestError, RateLimitExceededError
from .rate_limiter import RateLimiter
from .schema import NormalizedDatasetRecord


class BaseDatasetConnector(ABC):
    """Base class for every dataset connector.

    Subclasses set the class attribute :attr:`source_name` and implement the
    three abstract methods below. Every outbound request goes through
    :meth:`_request_with_rate_limit`, which acquires a rate-limiter token and
    retries only transient failures, so throttling and retry policy never leak
    into a connector.

    ``rate_limiter`` defaults to :meth:`RateLimiter.default_for` for this
    connector's :attr:`source_name`. ``sleep_func`` is injectable so tests can
    exercise the backoff path without waiting in real time. ``credentials`` is
    optional auth material a subclass may use; the base class only stores it.
    """

    #: Short identifier for the source, e.g. ``"zenodo"``. Set by subclasses.
    source_name: str

    #: Total request attempts before the retry loop gives up.
    _MAX_ATTEMPTS = 3
    #: Base backoff delay in seconds; doubled on each successive retry.
    _BACKOFF_BASE_SECONDS = 0.5
    #: Sent on every request. Some sources (Harvard Dataverse's native API
    #: among them) answer the default ``python-requests/x.y`` agent with a 403,
    #: so identifying the client is a transport concern, not a per-connector one.
    _USER_AGENT = "research-connectors/0.1 (+https://github.com/solveXDaaS)"

    def __init__(
        self,
        rate_limiter: Optional[RateLimiter] = None,
        timeout_seconds: int = 30,
        *,
        sleep_func: Callable[[float], None] = time.sleep,
        credentials: Optional[SourceCredentials] = None,
    ) -> None:
        self.rate_limiter = rate_limiter or RateLimiter.default_for(self.source_name)
        self.timeout_seconds = timeout_seconds
        self.session = requests.Session()
        self.session.headers["User-Agent"] = self._USER_AGENT
        self._sleep = sleep_func
        self.credentials = credentials
        self._last_diagnostics: Optional[SearchDiagnostics] = None

    @abstractmethod
    def search_datasets(
        self, query: str, max_results: int = 25
    ) -> List[NormalizedDatasetRecord]:
        """Search the source and return normalized dataset records."""

    @abstractmethod
    def get_dataset_by_id(self, source_record_id: str) -> NormalizedDatasetRecord:
        """Fetch a single record by its source-specific identifier."""

    @abstractmethod
    def _normalize_record(
        self, raw_record: dict[str, Any]
    ) -> NormalizedDatasetRecord:
        """Map one raw source record into a :class:`NormalizedDatasetRecord`."""

    @property
    def last_diagnostics(self) -> Optional[SearchDiagnostics]:
        """Diagnostics for the most recent :meth:`search_datasets` call.

        ``None`` before the first search, and after a search that raised.
        """
        return self._last_diagnostics

    def search_with_diagnostics(
        self, query: str, max_results: int = 25
    ) -> SearchResult:
        """Search, returning the records paired with why they were returned.

        The plain :meth:`search_datasets` stays the primary entry point; this
        wrapper is for callers that must tell "the source has nothing" apart
        from "the query could never have matched".
        """
        self._last_diagnostics = None
        records = self.search_datasets(query, max_results)
        diagnostics = self._last_diagnostics or SearchDiagnostics(
            source_name=self.source_name,
            query=query,
            outcome=(
                SearchOutcome.RESULTS
                if records
                else SearchOutcome.SOURCE_RETURNED_EMPTY
            ),
            strategy="server",
            records_returned=len(records),
            detail="connector reported no diagnostics",
        )
        return SearchResult(records=records, diagnostics=diagnostics)

    def _note_search(
        self,
        query: str,
        records: List[NormalizedDatasetRecord],
        *,
        strategy: FilterStrategy,
        outcome: Optional[SearchOutcome] = None,
        candidates_scanned: Optional[int] = None,
        corpus_size: Optional[int] = None,
        matches_before_truncation: Optional[int] = None,
        partial_matches: Optional[int] = None,
        detail: str = "",
    ) -> List[NormalizedDatasetRecord]:
        """Record why this search returned ``records``, then return them.

        Connectors end ``search_datasets`` with ``return self._note_search(...)``
        so the records and their explanation can never drift apart. ``outcome``
        is inferred from the counts unless the source signalled something the
        counts cannot express (e.g. OpenML's HTTP 412 for "no match").
        """
        if outcome is None:
            outcome = self._infer_outcome(
                records, strategy, candidates_scanned, corpus_size
            )
        self._last_diagnostics = SearchDiagnostics(
            source_name=self.source_name,
            query=query,
            outcome=outcome,
            strategy=strategy,
            records_returned=len(records),
            candidates_scanned=candidates_scanned,
            corpus_size=corpus_size,
            matches_before_truncation=matches_before_truncation,
            partial_matches=partial_matches,
            detail=detail,
        )
        return records

    def _infer_outcome(
        self,
        records: List[NormalizedDatasetRecord],
        strategy: FilterStrategy,
        candidates_scanned: Optional[int],
        corpus_size: Optional[int],
    ) -> SearchOutcome:
        """Classify an empty result from what the connector observed."""
        if records:
            return SearchOutcome.RESULTS
        if strategy == "server" or not candidates_scanned:
            return SearchOutcome.SOURCE_RETURNED_EMPTY
        if corpus_size is not None and corpus_size > candidates_scanned:
            return SearchOutcome.SCAN_WINDOW_TOO_SMALL
        return SearchOutcome.FILTERED_OUT_LOCALLY

    def _request_with_rate_limit(
        self, method: str, url: str, **kwargs: Any
    ) -> requests.Response:
        """Make a rate-limited HTTP request, retrying only transient failures.

        Acquires a rate-limiter token before every attempt. Retries 5xx
        responses, 429 responses, and requests timeout/connection errors up to
        :attr:`_MAX_ATTEMPTS` times with exponential backoff. 4xx responses
        other than 429 are never retried and raise :class:`APIRequestError`
        immediately. When retries are exhausted, a run of 429s raises
        :class:`RateLimitExceededError` and anything else raises
        :class:`APIRequestError`.
        """
        kwargs.setdefault("timeout", self.timeout_seconds)
        rate_limited = False
        last_status = 0
        for attempt in range(self._MAX_ATTEMPTS):
            self.rate_limiter.acquire()
            try:
                response = self.session.request(method, url, **kwargs)
            except (
                requests.exceptions.Timeout,
                requests.exceptions.ConnectionError,
            ):
                rate_limited = False
                last_status = 0
            else:
                if response.status_code < 400:
                    return response
                if not (response.status_code == 429 or response.status_code >= 500):
                    # 4xx client error other than 429: never retried.
                    raise APIRequestError(
                        self.source_name, response.status_code, url
                    )
                rate_limited = response.status_code == 429
                last_status = response.status_code

            if attempt < self._MAX_ATTEMPTS - 1:
                self._sleep(self._BACKOFF_BASE_SECONDS * (2**attempt))

        if rate_limited:
            raise RateLimitExceededError(
                f"{self.source_name} rate limit exceeded for {url} "
                f"after {self._MAX_ATTEMPTS} attempts"
            )
        raise APIRequestError(self.source_name, last_status, url)

    def _parse_json(self, response: requests.Response) -> Any:
        """Parse a response body as JSON, translating malformed bodies.

        A source can return a 2xx/3xx status with a body that isn't valid
        JSON — e.g. an anti-bot challenge page. Raises
        :class:`APIRequestError` in that case instead of letting the
        underlying ``ValueError`` escape.
        """
        try:
            return response.json()
        except ValueError as exc:
            raise APIRequestError(
                self.source_name, response.status_code, response.url or ""
            ) from exc
