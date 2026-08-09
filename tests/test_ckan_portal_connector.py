"""Tests for CkanPortalConnector, driven by saved sample responses only."""

import json
from pathlib import Path
from typing import Any, Callable
from unittest import mock

import pytest
import requests

from research_connectors.ckan_portal_connector import CkanPortalConnector
from research_connectors.exceptions import NormalizationError, RecordNotFoundError
from research_connectors.rate_limiter import RateLimiter
from research_connectors.schema import NormalizedDatasetRecord

_FIXTURES = Path(__file__).parent / "fixtures"


class _TestCkanConnector(CkanPortalConnector):
    """A minimal concrete CKAN portal subclass for testing the shared base."""

    source_name = "test_ckan"
    portal_base_url = "https://example-ckan.test"


def _load(name: str) -> Any:
    return json.loads((_FIXTURES / name).read_text())


def _response(status_code: int, payload: Any = None) -> mock.Mock:
    resp = mock.Mock()
    resp.status_code = status_code
    resp.json.return_value = payload
    return resp


def _connector(session_request: Callable[..., Any]) -> _TestCkanConnector:
    """A _TestCkanConnector with a mocked session and a no-op rate limiter."""
    connector = _TestCkanConnector(
        rate_limiter=mock.Mock(spec=RateLimiter), sleep_func=lambda s: None
    )
    connector.session = mock.Mock(spec=requests.Session)
    connector.session.request = session_request
    return connector


def test_search_queries_package_search_with_expected_params() -> None:
    request = mock.Mock(return_value=_response(200, _load("ckan_package_search.json")))
    connector = _connector(request)

    connector.search_datasets("water", max_results=5)

    args, kwargs = request.call_args
    assert args[0] == "GET"
    assert args[1] == "https://example-ckan.test/api/3/action/package_search"
    assert kwargs["params"] == {"q": "water", "rows": 5}


def test_search_normalizes_results() -> None:
    request = mock.Mock(return_value=_response(200, _load("ckan_package_search.json")))
    connector = _connector(request)

    results = connector.search_datasets("water")

    assert len(results) == 1
    assert isinstance(results[0], NormalizedDatasetRecord)
    assert results[0].source_record_id == "a1b2c3d4-0000-0000-0000-000000000001"


def test_get_dataset_by_id_queries_package_show_with_expected_params() -> None:
    request = mock.Mock(return_value=_response(200, _load("ckan_package_show.json")))
    connector = _connector(request)

    record = connector.get_dataset_by_id("a1b2c3d4-0000-0000-0000-000000000001")

    args, kwargs = request.call_args
    assert args[0] == "GET"
    assert args[1] == "https://example-ckan.test/api/3/action/package_show"
    assert kwargs["params"] == {"id": "a1b2c3d4-0000-0000-0000-000000000001"}
    assert record.source_record_id == "a1b2c3d4-0000-0000-0000-000000000001"
    assert record.title == "Global Water Quality Index"


def test_get_dataset_by_id_raises_record_not_found_on_404() -> None:
    request = mock.Mock(return_value=_response(404))
    connector = _connector(request)

    with pytest.raises(RecordNotFoundError):
        connector.get_dataset_by_id("does-not-exist")


def test_get_dataset_by_id_raises_record_not_found_on_success_false() -> None:
    request = mock.Mock(
        return_value=_response(200, {"success": False, "error": {"message": "Not found"}})
    )
    connector = _connector(request)

    with pytest.raises(RecordNotFoundError):
        connector.get_dataset_by_id("does-not-exist")


def test_normalize_maps_every_field() -> None:
    package = _load("ckan_package_show.json")["result"]
    connector = _connector(mock.Mock())

    normalized = connector._normalize_record(package)

    assert normalized.source_name == "test_ckan"
    assert normalized.source_record_id == "a1b2c3d4-0000-0000-0000-000000000001"
    assert normalized.title == "Global Water Quality Index"
    assert normalized.description == (
        "A survey of water quality indicators across monitored river basins."
    )
    assert normalized.authors == ["Office of Water Data"]
    assert normalized.doi is None
    assert normalized.license == "cc-by-4.0"
    assert normalized.file_formats == ["csv", "json"]
    assert normalized.subjects == ["water", "environment"]
    assert normalized.date_published == "2023-04-11T00:00:00"
    assert normalized.url == (
        "https://example-ckan.test/dataset/global-water-quality-index"
    )
    assert normalized.publishing_agency == "Environmental Protection Agency"


def test_normalize_sets_license_unverified_open_access_and_preserves_raw_metadata() -> None:
    package = _load("ckan_package_show.json")["result"]
    connector = _connector(mock.Mock())

    normalized = connector._normalize_record(package)

    assert normalized.license_verified is False
    assert normalized.access_level == "open"
    # raw_metadata is the untouched, unreshaped source record.
    assert normalized.raw_metadata == package
    assert normalized.raw_metadata is package


def test_normalize_defaults_author_to_empty_list_when_absent() -> None:
    package = dict(_load("ckan_package_show.json")["result"])
    del package["author"]
    connector = _connector(mock.Mock())

    normalized = connector._normalize_record(package)

    assert normalized.authors == []


def test_normalize_reraises_mapping_failure_as_normalization_error() -> None:
    connector = _connector(mock.Mock())

    # Missing the "title" key -> KeyError during mapping.
    with pytest.raises(NormalizationError):
        connector._normalize_record({"id": "1", "name": "x"})
