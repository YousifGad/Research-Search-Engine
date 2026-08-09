"""Tests for SocrataPortalConnector, driven by saved sample responses only."""

import json
from pathlib import Path
from typing import Any, Callable
from unittest import mock

import pytest
import requests

from research_connectors.credentials import SourceCredentials
from research_connectors.exceptions import NormalizationError, RecordNotFoundError
from research_connectors.rate_limiter import RateLimiter
from research_connectors.schema import NormalizedDatasetRecord
from research_connectors.socrata_portal_connector import SocrataPortalConnector

_FIXTURES = Path(__file__).parent / "fixtures"


class _TestSocrataConnector(SocrataPortalConnector):
    """A minimal concrete Socrata portal subclass for testing the shared base."""

    source_name = "test_socrata"
    portal_base_url = "https://example.data.socrata.test"


def _load(name: str) -> Any:
    return json.loads((_FIXTURES / name).read_text())


def _response(status_code: int, payload: Any = None) -> mock.Mock:
    resp = mock.Mock()
    resp.status_code = status_code
    resp.json.return_value = payload
    return resp


def _connector(
    session_request: Callable[..., Any], **kwargs: Any
) -> _TestSocrataConnector:
    """A _TestSocrataConnector with a mocked session and a no-op rate limiter."""
    kwargs.setdefault("rate_limiter", mock.Mock(spec=RateLimiter))
    kwargs.setdefault("sleep_func", lambda s: None)
    connector = _TestSocrataConnector(**kwargs)
    connector.session = mock.Mock(spec=requests.Session)
    connector.session.request = session_request
    return connector


def test_search_queries_discovery_api_with_expected_params() -> None:
    request = mock.Mock(
        return_value=_response(200, _load("socrata_catalog_search.json"))
    )
    connector = _connector(request)

    connector.search_datasets("disease", max_results=5)

    args, kwargs = request.call_args
    assert args[0] == "GET"
    assert args[1] == "https://api.us.socrata.com/api/catalog/v1"
    assert kwargs["params"] == {
        "domains": "example.data.socrata.test",
        "q": "disease",
        "limit": 5,
    }
    assert "headers" not in kwargs


def test_search_sends_app_token_header_when_set() -> None:
    request = mock.Mock(
        return_value=_response(200, _load("socrata_catalog_search.json"))
    )
    connector = _connector(
        request, credentials=SourceCredentials(app_token="secret-token")
    )

    connector.search_datasets("disease")

    _, kwargs = request.call_args
    assert kwargs["headers"] == {"X-App-Token": "secret-token"}


def test_search_normalizes_results() -> None:
    request = mock.Mock(
        return_value=_response(200, _load("socrata_catalog_search.json"))
    )
    connector = _connector(request)

    results = connector.search_datasets("disease")

    assert len(results) == 1
    assert isinstance(results[0], NormalizedDatasetRecord)
    assert results[0].source_record_id == "x9zy-8abc"


def test_get_dataset_by_id_queries_discovery_api_with_ids_param() -> None:
    request = mock.Mock(
        return_value=_response(200, _load("socrata_catalog_search.json"))
    )
    connector = _connector(request)

    record = connector.get_dataset_by_id("x9zy-8abc")

    args, kwargs = request.call_args
    assert args[0] == "GET"
    assert args[1] == "https://api.us.socrata.com/api/catalog/v1"
    assert kwargs["params"] == {
        "domains": "example.data.socrata.test",
        "ids": "x9zy-8abc",
    }
    assert record.source_record_id == "x9zy-8abc"


def test_get_dataset_by_id_raises_record_not_found_on_empty_results() -> None:
    request = mock.Mock(return_value=_response(200, {"results": []}))
    connector = _connector(request)

    with pytest.raises(RecordNotFoundError):
        connector.get_dataset_by_id("does-not-exist")


def test_normalize_maps_every_field() -> None:
    item = _load("socrata_catalog_search.json")["results"][0]
    connector = _connector(mock.Mock())

    normalized = connector._normalize_record(item)

    assert normalized.source_name == "test_socrata"
    assert normalized.source_record_id == "x9zy-8abc"
    assert normalized.title == "Weekly Provisional Counts of Notifiable Diseases"
    assert normalized.description == (
        "Weekly provisional counts of select notifiable disease conditions "
        "reported by state and territorial health departments."
    )
    assert normalized.authors == ["National Notifiable Diseases Surveillance System"]
    assert normalized.doi is None
    assert normalized.license == "Public Domain U.S. Government"
    assert normalized.file_formats == ["csv", "json"]
    assert normalized.subjects == [
        "infectious disease",
        "surveillance",
        "public health",
    ]
    assert normalized.date_published == "2020-03-15T08:30:00.000Z"
    assert normalized.url == "https://data.cdc.gov/d/x9zy-8abc"


def test_normalize_sets_license_unverified_open_access_and_preserves_raw_metadata() -> (
    None
):
    item = _load("socrata_catalog_search.json")["results"][0]
    connector = _connector(mock.Mock())

    normalized = connector._normalize_record(item)

    assert normalized.license_verified is False
    assert normalized.access_level == "open"
    # raw_metadata is the untouched, unreshaped source record.
    assert normalized.raw_metadata == item
    assert normalized.raw_metadata is item


def test_normalize_defaults_authors_to_empty_list_when_attribution_absent() -> None:
    item = _load("socrata_catalog_search.json")["results"][0]
    item = dict(item)
    item["resource"] = dict(item["resource"])
    del item["resource"]["attribution"]
    connector = _connector(mock.Mock())

    normalized = connector._normalize_record(item)

    assert normalized.authors == []


def test_normalize_reraises_mapping_failure_as_normalization_error() -> None:
    connector = _connector(mock.Mock())

    # Missing "resource" key entirely -> KeyError during mapping.
    with pytest.raises(NormalizationError):
        connector._normalize_record({"link": "https://example.test/d/1"})


def test_default_rate_limiter_used_when_no_app_token() -> None:
    connector = _TestSocrataConnector()

    assert connector.rate_limiter.max_requests_per_minute == 30


def test_app_token_swaps_in_120_req_min_rate_limiter_when_unset() -> None:
    connector = _TestSocrataConnector(
        credentials=SourceCredentials(app_token="secret-token")
    )

    assert connector.rate_limiter.max_requests_per_minute == 120


def test_explicit_rate_limiter_is_not_overridden_even_with_app_token() -> None:
    explicit = RateLimiter(5)
    connector = _TestSocrataConnector(
        rate_limiter=explicit,
        credentials=SourceCredentials(app_token="secret-token"),
    )

    assert connector.rate_limiter is explicit
