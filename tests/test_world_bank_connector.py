"""Tests for the WorldBankConnector, driven by saved sample responses only."""

import json
from pathlib import Path
from typing import Any, Callable
from unittest import mock

import pytest
import requests

from research_connectors.connectors.world_bank_connector import WorldBankConnector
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


def _connector(session_request: Callable[..., Any]) -> WorldBankConnector:
    """A WorldBankConnector with a mocked session and a no-op rate limiter."""
    connector = WorldBankConnector(
        rate_limiter=mock.Mock(spec=RateLimiter), sleep_func=lambda s: None
    )
    connector.session = mock.Mock(spec=requests.Session)
    connector.session.request = session_request
    return connector


def test_source_name_is_world_bank() -> None:
    assert WorldBankConnector.source_name == "world_bank"


def test_search_queries_indicator_endpoint_with_expected_params() -> None:
    request = mock.Mock(return_value=_response(200, _load("world_bank_search.json")))
    connector = _connector(request)

    connector.search_datasets("GDP", max_results=5)

    args, kwargs = request.call_args
    assert args[0] == "GET"
    assert args[1] == "https://api.worldbank.org/v2/indicator"
    assert kwargs["params"] == {"format": "json", "per_page": 5}


def test_search_unwraps_envelope_and_filters_by_name() -> None:
    request = mock.Mock(return_value=_response(200, _load("world_bank_search.json")))
    connector = _connector(request)

    results = connector.search_datasets("gdp")

    # The fixture holds two indicators; only the GDP one matches the query.
    assert len(results) == 1
    assert isinstance(results[0], NormalizedDatasetRecord)
    assert results[0].source_record_id == "NY.GDP.MKTP.CD"


def test_search_returns_empty_when_no_name_matches() -> None:
    request = mock.Mock(return_value=_response(200, _load("world_bank_search.json")))
    connector = _connector(request)

    assert connector.search_datasets("no-such-indicator") == []


def test_normalize_maps_every_field() -> None:
    record = _load("world_bank_indicator.json")[1][0]
    connector = _connector(mock.Mock())

    normalized = connector._normalize_record(record)

    assert normalized.source_name == "world_bank"
    assert normalized.source_record_id == "NY.GDP.MKTP.CD"
    assert normalized.title == "GDP (current US$)"
    assert normalized.description == record["sourceNote"]
    assert normalized.authors == ["World Development Indicators"]
    assert normalized.doi is None
    assert normalized.url == (
        "https://data.worldbank.org/indicator/NY.GDP.MKTP.CD"
    )
    assert normalized.date_published is None
    assert normalized.subjects == ["Economy & Growth"]
    assert normalized.file_formats == ["json"]


def test_normalize_sets_license_unverified_and_preserves_raw_metadata() -> None:
    record = _load("world_bank_indicator.json")[1][0]
    connector = _connector(mock.Mock())

    normalized = connector._normalize_record(record)

    assert normalized.license_verified is False
    # raw_metadata is the untouched, unreshaped source record.
    assert normalized.raw_metadata == record
    assert normalized.raw_metadata is record


def test_get_dataset_by_id_fetches_single_record() -> None:
    request = mock.Mock(
        return_value=_response(200, _load("world_bank_indicator.json"))
    )
    connector = _connector(request)

    record = connector.get_dataset_by_id("NY.GDP.MKTP.CD")

    args, kwargs = request.call_args
    assert args[1] == "https://api.worldbank.org/v2/indicator/NY.GDP.MKTP.CD"
    assert kwargs["params"] == {"format": "json"}
    assert record.source_record_id == "NY.GDP.MKTP.CD"
    assert record.title == "GDP (current US$)"


def test_get_dataset_by_id_raises_record_not_found_on_empty_list() -> None:
    # Valid envelope but an empty record list in element 1.
    request = mock.Mock(return_value=_response(200, [{"page": 1, "total": 0}, []]))
    connector = _connector(request)

    with pytest.raises(RecordNotFoundError):
        connector.get_dataset_by_id("BAD.INDICATOR")


def test_get_dataset_by_id_raises_record_not_found_when_records_absent() -> None:
    # World Bank returns a single-element error envelope for an unknown id.
    error_envelope = [
        {"message": [{"id": "120", "key": "Invalid value", "value": "not valid"}]}
    ]
    request = mock.Mock(return_value=_response(200, error_envelope))
    connector = _connector(request)

    with pytest.raises(RecordNotFoundError):
        connector.get_dataset_by_id("BAD.INDICATOR")


def test_normalize_reraises_mapping_failure_as_normalization_error() -> None:
    connector = _connector(mock.Mock())

    # Missing the "id" key -> KeyError during mapping.
    with pytest.raises(NormalizationError):
        connector._normalize_record({"name": "orphan"})
