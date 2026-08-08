"""Tests for the Re3dataConnector, driven by saved sample XML only."""

from pathlib import Path
from typing import Any, Callable
from unittest import mock

import pytest
import requests

from research_connectors.connectors.re3data_connector import Re3dataConnector
from research_connectors.exceptions import NormalizationError, RecordNotFoundError
from research_connectors.rate_limiter import RateLimiter
from research_connectors.schema import NormalizedDatasetRecord

_FIXTURES = Path(__file__).parent / "fixtures"

_ZENODO_DESCRIPTION = (
    "Zenodo is a general-purpose open-access repository operated by CERN that "
    "allows researchers to deposit datasets, software, and publications."
)


def _load(name: str) -> bytes:
    return (_FIXTURES / name).read_bytes()


def _response(status_code: int, content: bytes = b"") -> mock.Mock:
    resp = mock.Mock()
    resp.status_code = status_code
    resp.content = content
    return resp


def _connector(session_request: Callable[..., Any]) -> Re3dataConnector:
    """A Re3dataConnector with a mocked session and a no-op rate limiter."""
    connector = Re3dataConnector(
        rate_limiter=mock.Mock(spec=RateLimiter), sleep_func=lambda s: None
    )
    connector.session = mock.Mock(spec=requests.Session)
    connector.session.request = session_request
    return connector


def test_source_name_is_re3data() -> None:
    assert Re3dataConnector.source_name == "re3data"


def test_search_queries_repositories_endpoint_with_query_param() -> None:
    request = mock.Mock(
        return_value=_response(200, _load("re3data_repositories.xml"))
    )
    connector = _connector(request)

    connector.search_datasets("climate")

    args, kwargs = request.call_args
    assert args[0] == "GET"
    assert args[1] == "https://www.re3data.org/api/beta/repositories"
    assert kwargs["params"] == {"query": "climate"}


def test_search_truncates_to_max_results() -> None:
    request = mock.Mock(
        return_value=_response(200, _load("re3data_repositories.xml"))
    )
    connector = _connector(request)

    # The fixture holds two repositories; max_results caps the returned list.
    results = connector.search_datasets("climate", max_results=1)

    assert len(results) == 1


def test_search_normalizes_repositories_with_record_type_flag() -> None:
    request = mock.Mock(
        return_value=_response(200, _load("re3data_repositories.xml"))
    )
    connector = _connector(request)

    results = connector.search_datasets("climate")

    assert len(results) == 2
    assert all(isinstance(r, NormalizedDatasetRecord) for r in results)
    assert [r.source_record_id for r in results] == [
        "r3d100010468",
        "r3d100010134",
    ]
    assert all(r.raw_metadata["record_type"] == "repository" for r in results)


def test_get_dataset_by_id_fetches_repository_and_maps_fields() -> None:
    request = mock.Mock(
        return_value=_response(200, _load("re3data_repository.xml"))
    )
    connector = _connector(request)

    record = connector.get_dataset_by_id("r3d100010468")

    args, _ = request.call_args
    assert args[1] == (
        "https://www.re3data.org/api/beta/repository/r3d100010468"
    )
    assert record.source_name == "re3data"
    assert record.source_record_id == "r3d100010468"
    assert record.title == "Zenodo"
    assert record.description == _ZENODO_DESCRIPTION
    assert record.url == "https://zenodo.org/"
    assert record.subjects == ["2 Life Sciences", "4 Natural Sciences"]
    # Repositories carry no authors, doi, or file formats.
    assert record.authors == []
    assert record.doi is None
    assert record.file_formats == []
    assert record.license is None


def test_normalize_sets_record_type_and_license_unverified() -> None:
    request = mock.Mock(
        return_value=_response(200, _load("re3data_repository.xml"))
    )
    connector = _connector(request)

    record = connector.get_dataset_by_id("r3d100010468")

    assert record.license_verified is False
    assert record.raw_metadata["record_type"] == "repository"


def test_get_dataset_by_id_raises_record_not_found_on_404() -> None:
    request = mock.Mock(return_value=_response(404))
    connector = _connector(request)

    with pytest.raises(RecordNotFoundError):
        connector.get_dataset_by_id("does-not-exist")


def test_normalize_reraises_mapping_failure_as_normalization_error() -> None:
    connector = _connector(mock.Mock())

    # An empty dict is missing the required "id" key -> KeyError while mapping.
    with pytest.raises(NormalizationError):
        connector._normalize_record({})


def test_search_raises_normalization_error_on_malformed_xml() -> None:
    request = mock.Mock(return_value=_response(200, b"<list><repository>"))
    connector = _connector(request)

    with pytest.raises(NormalizationError):
        connector.search_datasets("climate")
