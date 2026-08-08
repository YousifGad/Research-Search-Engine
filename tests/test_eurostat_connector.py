"""Tests for the EurostatConnector, driven by saved sample SDMX XML only."""

from pathlib import Path
from typing import Any, Callable
from unittest import mock

import pytest
import requests

from research_connectors.connectors.eurostat_connector import EurostatConnector
from research_connectors.exceptions import NormalizationError, RecordNotFoundError
from research_connectors.rate_limiter import RateLimiter
from research_connectors.schema import NormalizedDatasetRecord

_FIXTURES = Path(__file__).parent / "fixtures"

_GDP_TITLE = "GDP and main components (output, expenditure and income)"
_GDP_DESCRIPTION = (
    "Gross domestic product (GDP) and main components by output, expenditure "
    "and income."
)


def _load(name: str) -> bytes:
    return (_FIXTURES / name).read_bytes()


def _response(status_code: int, content: bytes = b"") -> mock.Mock:
    resp = mock.Mock()
    resp.status_code = status_code
    resp.content = content
    return resp


def _connector(session_request: Callable[..., Any]) -> EurostatConnector:
    """An EurostatConnector with a mocked session and a no-op rate limiter."""
    connector = EurostatConnector(
        rate_limiter=mock.Mock(spec=RateLimiter), sleep_func=lambda s: None
    )
    connector.session = mock.Mock(spec=requests.Session)
    connector.session.request = session_request
    return connector


def test_source_name_is_eurostat() -> None:
    assert EurostatConnector.source_name == "eurostat"


def test_search_queries_dataflow_endpoint() -> None:
    request = mock.Mock(
        return_value=_response(200, _load("eurostat_dataflows.xml"))
    )
    connector = _connector(request)

    connector.search_datasets("unemployment")

    args, _ = request.call_args
    assert args[0] == "GET"
    assert args[1] == (
        "https://ec.europa.eu/eurostat/api/dissemination/sdmx/2.1/"
        "dataflow/ESTAT/all"
    )


def test_search_filters_by_query() -> None:
    request = mock.Mock(
        return_value=_response(200, _load("eurostat_dataflows.xml"))
    )
    connector = _connector(request)

    results = connector.search_datasets("unemployment")

    assert len(results) == 1
    assert results[0].source_record_id == "une_rt_a"


def test_search_truncates_to_max_results() -> None:
    request = mock.Mock(
        return_value=_response(200, _load("eurostat_dataflows.xml"))
    )
    connector = _connector(request)

    # An empty query matches every dataflow (three in the fixture); max_results
    # caps the returned list.
    results = connector.search_datasets("", max_results=2)

    assert len(results) == 2


def test_get_dataset_by_id_fetches_dataflow_and_maps_fields() -> None:
    request = mock.Mock(
        return_value=_response(200, _load("eurostat_dataflow.xml"))
    )
    connector = _connector(request)

    record = connector.get_dataset_by_id("nama_10_gdp")

    args, _ = request.call_args
    assert args[1] == (
        "https://ec.europa.eu/eurostat/api/dissemination/sdmx/2.1/"
        "dataflow/ESTAT/nama_10_gdp"
    )
    assert isinstance(record, NormalizedDatasetRecord)
    assert record.source_name == "eurostat"
    assert record.source_record_id == "nama_10_gdp"
    assert record.title == _GDP_TITLE
    assert record.description == _GDP_DESCRIPTION
    assert record.url == (
        "https://ec.europa.eu/eurostat/databrowser/view/nama_10_gdp/"
        "default/table"
    )
    assert record.authors == ["Eurostat"]
    assert record.doi is None
    assert record.file_formats == ["tsv", "json"]


def test_normalize_prefers_english_name_over_other_languages() -> None:
    request = mock.Mock(
        return_value=_response(200, _load("eurostat_dataflow.xml"))
    )
    connector = _connector(request)

    # The GDP dataflow in the multi-language fixture carries both an English and
    # a German Name; the English one wins.
    record = connector.get_dataset_by_id("nama_10_gdp")

    assert record.title == _GDP_TITLE


def test_normalize_sets_license_unverified_and_keeps_parsed_payload() -> None:
    request = mock.Mock(
        return_value=_response(200, _load("eurostat_dataflow.xml"))
    )
    connector = _connector(request)

    record = connector.get_dataset_by_id("nama_10_gdp")

    assert record.license is None
    assert record.license_verified is False
    assert record.raw_metadata["id"] == "nama_10_gdp"
    assert record.raw_metadata["name"] == _GDP_TITLE


def test_get_dataset_by_id_raises_record_not_found_when_empty() -> None:
    request = mock.Mock(return_value=_response(200, _load("eurostat_empty.xml")))
    connector = _connector(request)

    with pytest.raises(RecordNotFoundError):
        connector.get_dataset_by_id("does_not_exist")


def test_normalize_reraises_mapping_failure_as_normalization_error() -> None:
    connector = _connector(mock.Mock())

    # An empty dict is missing the required "id" key -> KeyError while mapping.
    with pytest.raises(NormalizationError):
        connector._normalize_record({})


def test_search_raises_normalization_error_on_malformed_xml() -> None:
    request = mock.Mock(return_value=_response(200, b"<mes:Structure>"))
    connector = _connector(request)

    with pytest.raises(NormalizationError):
        connector.search_datasets("gdp")
