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
        self._sleep = sleep_func
        self.credentials = credentials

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
