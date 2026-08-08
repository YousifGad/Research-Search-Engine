"""Tests for the HarvardDataverseConnector, driven by saved responses only."""

import json
from pathlib import Path
from typing import Any, Callable
from unittest import mock

import pytest
import requests

from research_connectors.connectors.harvard_dataverse_connector import (
    HarvardDataverseConnector,
)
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


def _connector(session_request: Callable[..., Any]) -> HarvardDataverseConnector:
    """A HarvardDataverseConnector with a mocked session and no-op limiter."""
    connector = HarvardDataverseConnector(
        rate_limiter=mock.Mock(spec=RateLimiter), sleep_func=lambda s: None
    )
    connector.session = mock.Mock(spec=requests.Session)
    connector.session.request = session_request
    return connector


def test_source_name_is_harvard_dataverse() -> None:
    assert HarvardDataverseConnector.source_name == "harvard_dataverse"


def test_search_queries_search_endpoint_with_expected_params() -> None:
    request = mock.Mock(
        return_value=_response(200, _load("harvard_dataverse_search.json"))
    )
    connector = _connector(request)

    connector.search_datasets("climate", max_results=10)

    args, kwargs = request.call_args
    assert args[0] == "GET"
    assert args[1] == "https://dataverse.harvard.edu/api/search"
    assert kwargs["params"] == {"q": "climate", "type": "dataset", "per_page": 10}


def test_search_reads_data_items_and_normalizes() -> None:
    request = mock.Mock(
        return_value=_response(200, _load("harvard_dataverse_search.json"))
    )
    connector = _connector(request)

    results = connector.search_datasets("climate")

    assert len(results) == 1
    assert isinstance(results[0], NormalizedDatasetRecord)
    assert results[0].source_record_id == "doi:10.7910/DVN/ABC123"


def test_normalize_maps_every_field() -> None:
    record = _load("harvard_dataverse_search.json")["data"]["items"][0]
    connector = _connector(mock.Mock())

    normalized = connector._normalize_record(record)

    assert normalized.source_name == "harvard_dataverse"
    assert normalized.source_record_id == "doi:10.7910/DVN/ABC123"
    assert normalized.doi == "doi:10.7910/DVN/ABC123"
    assert normalized.title == "Global Climate Change Survey Data"
    assert normalized.description == (
        "Survey responses on climate change attitudes across 30 countries."
    )
    assert normalized.authors == ["Doe, Jane", "Smith, John"]
    assert normalized.url == (
        "https://dataverse.harvard.edu/dataset.xhtml"
        "?persistentId=doi:10.7910/DVN/ABC123"
    )
    assert normalized.date_published == "2023-06-01T00:00:00Z"
    assert normalized.subjects == [
        "Social Sciences",
        "Earth and Environmental Sciences",
    ]
    assert normalized.file_formats == ["text/csv", "application/pdf"]


def test_normalize_defaults_file_formats_to_empty_list() -> None:
    record = _load("harvard_dataverse_search.json")["data"]["items"][0]
    del record["fileFormats"]
    connector = _connector(mock.Mock())

    normalized = connector._normalize_record(record)

    assert normalized.file_formats == []


def test_normalize_sets_license_unverified_and_preserves_raw_metadata() -> None:
    record = _load("harvard_dataverse_search.json")["data"]["items"][0]
    connector = _connector(mock.Mock())

    normalized = connector._normalize_record(record)

    assert normalized.license_verified is False
    # raw_metadata is the untouched, unreshaped source record.
    assert normalized.raw_metadata == record
    assert normalized.raw_metadata is record


def test_get_dataset_by_id_fetches_single_record_with_persistent_id() -> None:
    request = mock.Mock(
        return_value=_response(200, _load("harvard_dataverse_dataset.json"))
    )
    connector = _connector(request)

    record = connector.get_dataset_by_id("doi:10.7910/DVN/ABC123")

    args, kwargs = request.call_args
    assert args[1] == "https://dataverse.harvard.edu/api/datasets/:persistentId"
    assert kwargs["params"] == {"persistentId": "doi:10.7910/DVN/ABC123"}
    assert record.source_record_id == "doi:10.7910/DVN/ABC123"
    assert record.title == "Global Climate Change Survey Data"


def test_get_dataset_by_id_raises_record_not_found_on_404() -> None:
    request = mock.Mock(return_value=_response(404))
    connector = _connector(request)

    with pytest.raises(RecordNotFoundError):
        connector.get_dataset_by_id("doi:10.7910/DVN/MISSING")


def test_normalize_reraises_mapping_failure_as_normalization_error() -> None:
    connector = _connector(mock.Mock())

    # Missing the "global_id" key -> KeyError during mapping.
    with pytest.raises(NormalizationError):
        connector._normalize_record({"name": "no global id"})
