"""Tests for the BaseDatasetConnector HTTP, retry, and backoff mechanics."""

from typing import Any, List
from unittest import mock

import pytest
import requests

from research_connectors.base import BaseDatasetConnector
from research_connectors.credentials import SourceCredentials
from research_connectors.exceptions import APIRequestError, RateLimitExceededError
from research_connectors.rate_limiter import RateLimiter
from research_connectors.schema import NormalizedDatasetRecord


class _DummyConnector(BaseDatasetConnector):
    """Minimal concrete connector exercising only the base HTTP plumbing."""

    source_name = "dummy"

    def search_datasets(
        self, query: str, max_results: int = 25
    ) -> List[NormalizedDatasetRecord]:  # pragma: no cover - not exercised
        raise NotImplementedError

    def get_dataset_by_id(
        self, source_record_id: str
    ) -> NormalizedDatasetRecord:  # pragma: no cover - not exercised
        raise NotImplementedError

    def _normalize_record(
        self, raw_record: dict[str, Any]
    ) -> NormalizedDatasetRecord:  # pragma: no cover - not exercised
        raise NotImplementedError


def _response(status_code: int) -> mock.Mock:
    resp = mock.Mock()
    resp.status_code = status_code
    return resp


def _build(session_request: Any) -> _DummyConnector:
    """A dummy connector with a mocked session and a counting rate limiter."""
    rate_limiter = mock.Mock(spec=RateLimiter)
    connector = _DummyConnector(rate_limiter=rate_limiter, sleep_func=lambda s: None)
    connector.session = mock.Mock(spec=requests.Session)
    connector.session.request = session_request
    return connector


def test_2xx_response_is_returned_without_retry() -> None:
    ok = _response(200)
    request = mock.Mock(return_value=ok)
    connector = _build(request)

    result = connector._request_with_rate_limit("GET", "https://x/y")

    assert result is ok
    assert request.call_count == 1
    assert connector.rate_limiter.acquire.call_count == 1


def test_500_is_retried_three_times_then_raises_api_request_error() -> None:
    request = mock.Mock(return_value=_response(500))
    connector = _build(request)

    with pytest.raises(APIRequestError) as excinfo:
        connector._request_with_rate_limit("GET", "https://x/y")

    assert request.call_count == 3
    # acquire() is called once per attempt.
    assert connector.rate_limiter.acquire.call_count == 3
    assert excinfo.value.status_code == 500
    assert excinfo.value.source_name == "dummy"
    assert excinfo.value.endpoint == "https://x/y"


def test_404_raises_immediately_with_no_retry() -> None:
    request = mock.Mock(return_value=_response(404))
    connector = _build(request)

    with pytest.raises(APIRequestError) as excinfo:
        connector._request_with_rate_limit("GET", "https://x/y")

    assert request.call_count == 1
    assert connector.rate_limiter.acquire.call_count == 1
    assert excinfo.value.status_code == 404


def test_exhausted_429s_raise_rate_limit_exceeded() -> None:
    request = mock.Mock(return_value=_response(429))
    connector = _build(request)

    with pytest.raises(RateLimitExceededError):
        connector._request_with_rate_limit("GET", "https://x/y")

    assert request.call_count == 3
    assert connector.rate_limiter.acquire.call_count == 3


def test_connection_error_is_retried_then_raises_api_request_error() -> None:
    request = mock.Mock(side_effect=requests.exceptions.ConnectionError())
    connector = _build(request)

    with pytest.raises(APIRequestError):
        connector._request_with_rate_limit("GET", "https://x/y")

    assert request.call_count == 3
    assert connector.rate_limiter.acquire.call_count == 3


def test_default_rate_limiter_is_built_from_source_name() -> None:
    connector = _DummyConnector()

    assert isinstance(connector.rate_limiter, RateLimiter)
    # "dummy" is unregistered, so default_for falls back to 30 req/min.
    assert connector.rate_limiter.max_requests_per_minute == 30


def test_credentials_defaults_to_none() -> None:
    connector = _DummyConnector()

    assert connector.credentials is None


def test_credentials_stores_whatever_instance_is_passed_in() -> None:
    credentials = SourceCredentials(token="t", app_token="a")
    connector = _DummyConnector(credentials=credentials)

    assert connector.credentials is credentials
