"""Tests for the OpenMlConnector, driven by saved sample responses only."""

import json
from pathlib import Path
from typing import Any, Callable
from unittest import mock

import pytest
import requests

from research_connectors.connectors.openml_connector import OpenMlConnector
from research_connectors.exceptions import NormalizationError, RecordNotFoundError
from research_connectors.rate_limiter import RateLimiter
from research_connectors.schema import NormalizedDatasetRecord

_FIXTURES = Path(__file__).parent / "fixtures"


def _load(name: str) -> Any:
    return json.loads((_FIXTURES / name).read_text())


def _response(status_code: int, payload: Any = None) -> mock.Mock:
    resp = mock.Mock()
    resp.status_code = status_code
    resp.json.return_value = payload
    return resp


def _connector(session_request: Callable[..., Any]) -> OpenMlConnector:
    """An OpenMlConnector with a mocked session and a no-op rate limiter."""
    connector = OpenMlConnector(
        rate_limiter=mock.Mock(spec=RateLimiter), sleep_func=lambda s: None
    )
    connector.session = mock.Mock(spec=requests.Session)
    connector.session.request = session_request
    return connector


def test_source_name_is_openml() -> None:
    assert OpenMlConnector.source_name == "openml"


def test_rate_limiter_default_is_registered() -> None:
    assert RateLimiter._DEFAULT_LIMITS["openml"] == 60


def test_search_queries_data_list_endpoint_with_expected_params() -> None:
    request = mock.Mock(return_value=_response(200, _load("openml_data_list.json")))
    connector = _connector(request)

    results = connector.search_datasets("iris", max_results=5)

    args, kwargs = request.call_args
    assert args[0] == "GET"
    assert args[1] == "https://www.openml.org/api/v1/json/data/list"
    assert kwargs["params"] == {"data_name": "iris"}
    assert len(results) == 2
    assert all(isinstance(r, NormalizedDatasetRecord) for r in results)


def test_search_truncates_to_max_results() -> None:
    request = mock.Mock(return_value=_response(200, _load("openml_data_list.json")))
    connector = _connector(request)

    results = connector.search_datasets("iris", max_results=1)

    assert len(results) == 1


def test_search_result_fields_from_list_item() -> None:
    request = mock.Mock(return_value=_response(200, _load("openml_data_list.json")))
    connector = _connector(request)

    results = connector.search_datasets("iris")

    first = results[0]
    assert first.source_record_id == "61"
    assert first.title == "iris"
    assert first.description is None
    assert first.authors == []
    assert first.license is None
    assert first.subjects == []
    assert first.date_published is None
    assert first.file_formats == ["arff"]
    assert first.doi is None
    assert first.access_level == "open"
    assert first.license_verified is False
    assert first.url == "https://www.openml.org/d/61"


def test_get_dataset_by_id_returns_normalized_record() -> None:
    request = mock.Mock(
        return_value=_response(200, _load("openml_data_description.json"))
    )
    connector = _connector(request)

    record = connector.get_dataset_by_id("61")

    args, kwargs = request.call_args
    assert args[1] == "https://www.openml.org/api/v1/json/data/61"
    assert record.source_record_id == "61"
    assert record.title == "iris"
    assert record.description is not None
    assert record.authors == ["R.A. Fisher"]
    assert record.license == "Public"
    assert record.subjects == ["study_1", "study_41", "uci"]
    assert record.date_published == "2014-04-06T23:19:28"
    assert record.file_formats == ["arff"]
    assert record.doi is None
    assert record.license_verified is False
    assert record.raw_metadata == _load("openml_data_description.json")[
        "data_set_description"
    ]


def test_get_dataset_by_id_raises_record_not_found_on_404() -> None:
    request = mock.Mock(return_value=_response(404))
    connector = _connector(request)

    with pytest.raises(RecordNotFoundError):
        connector.get_dataset_by_id("no-such-id")


def test_normalize_falls_back_between_id_and_did() -> None:
    connector = _connector(mock.Mock())

    from_list_item = connector._normalize_record(
        {"did": "1590", "name": "adult", "format": "ARFF"}
    )
    from_description = connector._normalize_record(
        {"id": "61", "name": "iris", "format": "ARFF"}
    )

    assert from_list_item.source_record_id == "1590"
    assert from_description.source_record_id == "61"


def test_normalize_reraises_mapping_failure_as_normalization_error() -> None:
    connector = _connector(mock.Mock())

    # Missing the "name" key -> KeyError during mapping.
    with pytest.raises(NormalizationError):
        connector._normalize_record({"did": "61", "format": "ARFF"})
