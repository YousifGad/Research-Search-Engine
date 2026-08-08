"""Tests for the ZenodoConnector, driven by saved sample responses only."""

import json
from pathlib import Path
from typing import Any, Callable
from unittest import mock

import pytest
import requests

from research_connectors.connectors.zenodo_connector import ZenodoConnector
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


def _connector(session_request: Callable[..., Any]) -> ZenodoConnector:
    """A ZenodoConnector with a mocked session and a no-op rate limiter."""
    connector = ZenodoConnector(
        rate_limiter=mock.Mock(spec=RateLimiter), sleep_func=lambda s: None
    )
    connector.session = mock.Mock(spec=requests.Session)
    connector.session.request = session_request
    return connector


def test_source_name_is_zenodo() -> None:
    assert ZenodoConnector.source_name == "zenodo"


def test_search_queries_records_endpoint_with_expected_params() -> None:
    request = mock.Mock(return_value=_response(200, _load("zenodo_search.json")))
    connector = _connector(request)

    connector.search_datasets("climate", max_results=5)

    args, kwargs = request.call_args
    assert args[0] == "GET"
    assert args[1] == "https://zenodo.org/api/records"
    assert kwargs["params"] == {"q": "climate", "size": 5, "type": "dataset"}


def test_search_normalizes_hits() -> None:
    request = mock.Mock(return_value=_response(200, _load("zenodo_search.json")))
    connector = _connector(request)

    results = connector.search_datasets("climate")

    assert len(results) == 1
    assert isinstance(results[0], NormalizedDatasetRecord)
    assert results[0].source_record_id == "1234567"


def test_normalize_maps_every_field() -> None:
    record = _load("zenodo_record.json")
    connector = _connector(mock.Mock())

    normalized = connector._normalize_record(record)

    assert normalized.source_name == "zenodo"
    assert normalized.source_record_id == "1234567"
    assert normalized.title == "Global Climate Dataset 2024"
    assert normalized.description == (
        "A dataset of global surface temperature measurements."
    )
    assert normalized.authors == ["Doe, Jane", "Smith, John"]
    assert normalized.doi == "10.5281/zenodo.1234567"
    assert normalized.license == "cc-by-4.0"
    assert normalized.url == "https://zenodo.org/records/1234567"
    assert normalized.date_published == "2024-03-15"
    assert normalized.subjects == ["climate", "temperature"]
    assert normalized.file_formats == ["csv", "json"]


def test_normalize_sets_license_unverified_and_preserves_raw_metadata() -> None:
    record = _load("zenodo_record.json")
    connector = _connector(mock.Mock())

    normalized = connector._normalize_record(record)

    assert normalized.license_verified is False
    # raw_metadata is the untouched, unreshaped source record.
    assert normalized.raw_metadata == record
    assert normalized.raw_metadata is record


def test_get_dataset_by_id_fetches_single_record() -> None:
    request = mock.Mock(return_value=_response(200, _load("zenodo_record.json")))
    connector = _connector(request)

    record = connector.get_dataset_by_id("1234567")

    args, _ = request.call_args
    assert args[1] == "https://zenodo.org/api/records/1234567"
    assert record.source_record_id == "1234567"
    assert record.title == "Global Climate Dataset 2024"


def test_get_dataset_by_id_raises_record_not_found_on_404() -> None:
    request = mock.Mock(return_value=_response(404))
    connector = _connector(request)

    with pytest.raises(RecordNotFoundError):
        connector.get_dataset_by_id("does-not-exist")


def test_normalize_reraises_mapping_failure_as_normalization_error() -> None:
    connector = _connector(mock.Mock())

    # Missing the "metadata" key -> KeyError during mapping.
    with pytest.raises(NormalizationError):
        connector._normalize_record({"id": 1})
