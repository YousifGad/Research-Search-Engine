"""Tests for the NasaEarthdataConnector, driven by saved sample responses only."""

import json
from pathlib import Path
from typing import Any, Callable
from unittest import mock

import pytest
import requests

from research_connectors.connectors.nasa_earthdata_connector import (
    NasaEarthdataConnector,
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


def _connector(session_request: Callable[..., Any]) -> NasaEarthdataConnector:
    """A NasaEarthdataConnector with a mocked session and a no-op rate limiter."""
    connector = NasaEarthdataConnector(
        rate_limiter=mock.Mock(spec=RateLimiter), sleep_func=lambda s: None
    )
    connector.session = mock.Mock(spec=requests.Session)
    connector.session.request = session_request
    return connector


def test_source_name_is_nasa_earthdata() -> None:
    assert NasaEarthdataConnector.source_name == "nasa_earthdata"


def test_rate_limiter_default_is_registered() -> None:
    assert RateLimiter._DEFAULT_LIMITS["nasa_earthdata"] == 30


def test_search_queries_collections_endpoint_with_expected_params() -> None:
    request = mock.Mock(
        return_value=_response(200, _load("nasa_collections_search.json"))
    )
    connector = _connector(request)

    results = connector.search_datasets("sea ice", max_results=5)

    args, kwargs = request.call_args
    assert args[0] == "GET"
    assert args[1] == "https://cmr.earthdata.nasa.gov/search/collections.json"
    assert kwargs["params"] == {"keyword": "sea ice", "page_size": 5}
    assert len(results) == 2
    assert all(isinstance(r, NormalizedDatasetRecord) for r in results)


def test_get_dataset_by_id_fetches_single_record() -> None:
    request = mock.Mock(return_value=_response(200, _load("nasa_collection.json")))
    connector = _connector(request)

    record = connector.get_dataset_by_id("C1200196931-SCIOPS")

    args, kwargs = request.call_args
    assert args[1] == "https://cmr.earthdata.nasa.gov/search/collections.json"
    assert kwargs["params"] == {"concept_id": "C1200196931-SCIOPS"}
    assert record.source_record_id == "C1200196931-SCIOPS"
    assert record.title == "MODIS/Terra Sea Ice Extent 5-Min L2 Swath 1km"


def test_get_dataset_by_id_raises_record_not_found_on_empty_entry() -> None:
    request = mock.Mock(return_value=_response(200, {"feed": {"entry": []}}))
    connector = _connector(request)

    with pytest.raises(RecordNotFoundError):
        connector.get_dataset_by_id("NO-SUCH-CONCEPT")


def test_normalize_maps_open_collection_fields() -> None:
    entry = _load("nasa_collections_search.json")["feed"]["entry"][0]
    connector = _connector(mock.Mock())

    normalized = connector._normalize_record(entry)

    assert normalized.source_name == "nasa_earthdata"
    assert normalized.source_record_id == "C1200196931-SCIOPS"
    assert normalized.title == entry["title"]
    assert normalized.description == entry["summary"]
    assert normalized.authors == ["SCIOPS"]
    assert normalized.url == "https://example.com/data/C1200196931-SCIOPS"
    assert normalized.date_published == "2000-02-24T00:00:00.000Z"
    assert normalized.temporal_coverage == (
        "2000-02-24T00:00:00.000Z/2020-12-31T23:59:59.000Z"
    )
    assert normalized.spatial_coverage == "-90 -180 90 180"
    assert normalized.doi == "10.5067/MODIS/MOD29.061"
    assert normalized.license is None
    assert normalized.license_verified is False
    assert normalized.file_formats == []
    assert normalized.access_level == "open"
    assert normalized.raw_metadata == entry
    assert normalized.raw_metadata is entry


def test_normalize_restricted_collection_sets_registration_required() -> None:
    entry = _load("nasa_collections_search.json")["feed"]["entry"][1]
    connector = _connector(mock.Mock())

    normalized = connector._normalize_record(entry)

    assert normalized.access_level == "registration_required"
    # No links on this entry, so the URL falls back to the concept page.
    assert normalized.url == (
        "https://cmr.earthdata.nasa.gov/search/concepts/C1600000000-LARC.html"
    )
    # Only time_start is present, so temporal_coverage stays unset.
    assert normalized.temporal_coverage is None
    assert normalized.spatial_coverage is None
    assert normalized.doi is None


def test_normalize_reraises_mapping_failure_as_normalization_error() -> None:
    connector = _connector(mock.Mock())

    # Missing the "title" key -> KeyError during mapping.
    with pytest.raises(NormalizationError):
        connector._normalize_record({"id": "orphan"})
