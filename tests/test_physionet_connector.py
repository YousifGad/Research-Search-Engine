"""Tests for the PhysioNetConnector, driven by saved sample responses only."""

import json
from pathlib import Path
from typing import Any, Callable
from unittest import mock

import pytest
import requests

from research_connectors.connectors.physionet_connector import PhysioNetConnector
from research_connectors.exceptions import (
    AccessRestrictedError,
    NormalizationError,
    RecordNotFoundError,
)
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


def _connector(session_request: Callable[..., Any]) -> PhysioNetConnector:
    """A PhysioNetConnector with a mocked session and a no-op rate limiter."""
    connector = PhysioNetConnector(
        rate_limiter=mock.Mock(spec=RateLimiter), sleep_func=lambda s: None
    )
    connector.session = mock.Mock(spec=requests.Session)
    connector.session.request = session_request
    return connector


def test_source_name_is_physionet() -> None:
    assert PhysioNetConnector.source_name == "physionet"


def test_rate_limiter_default_is_registered() -> None:
    assert RateLimiter._DEFAULT_LIMITS["physionet"] == 20


def test_search_queries_published_projects_endpoint_with_expected_params() -> None:
    request = mock.Mock(
        return_value=_response(200, _load("physionet_projects_search.json"))
    )
    connector = _connector(request)

    results = connector.search_datasets("mimic", max_results=5)

    args, kwargs = request.call_args
    assert args[0] == "GET"
    assert args[1] == "https://physionet.org/api/v1/projects/published/"
    assert kwargs["params"] == {"q": "mimic"}
    assert len(results) == 2
    assert all(isinstance(r, NormalizedDatasetRecord) for r in results)


def test_search_surfaces_both_open_and_restricted_tiers_unfiltered() -> None:
    request = mock.Mock(
        return_value=_response(200, _load("physionet_projects_search.json"))
    )
    connector = _connector(request)

    results = connector.search_datasets("mimic")

    access_levels = {r.source_record_id: r.access_level for r in results}
    assert access_levels == {
        "mimic-iv-demo": "open",
        "mimic-iv": "credentialed",
    }


def test_search_filters_client_side_by_title_substring() -> None:
    request = mock.Mock(
        return_value=_response(200, _load("physionet_projects_search.json"))
    )
    connector = _connector(request)

    results = connector.search_datasets("no-such-title-substring")

    assert results == []


def test_get_dataset_by_id_returns_normalized_record_for_open_project() -> None:
    request = mock.Mock(return_value=_response(200, _load("physionet_project.json")))
    connector = _connector(request)

    record = connector.get_dataset_by_id("mimic-iv-demo")

    args, kwargs = request.call_args
    assert args[1] == "https://physionet.org/api/v1/projects/published/mimic-iv-demo/"
    assert record.source_record_id == "mimic-iv-demo"
    assert record.title == "MIMIC-IV Clinical Database Demo"
    assert record.access_level == "open"
    assert record.license_verified is False


def test_get_dataset_by_id_raises_record_not_found_on_404() -> None:
    request = mock.Mock(return_value=_response(404))
    connector = _connector(request)

    with pytest.raises(RecordNotFoundError):
        connector.get_dataset_by_id("no-such-project")


def test_get_dataset_by_id_raises_access_restricted_for_restricted_project() -> None:
    restricted = _load("physionet_projects_search.json")[1]
    request = mock.Mock(return_value=_response(200, restricted))
    connector = _connector(request)

    with pytest.raises(AccessRestrictedError):
        connector.get_dataset_by_id("mimic-iv")


def test_normalize_maps_open_project_fields() -> None:
    project = _load("physionet_project.json")
    connector = _connector(mock.Mock())

    normalized = connector._normalize_record(project)

    assert normalized.source_name == "physionet"
    assert normalized.source_record_id == "mimic-iv-demo"
    assert normalized.title == project["title"]
    assert normalized.description == project["abstract"]
    assert normalized.authors == [
        "Alistair Johnson",
        "Tom Pollard",
        "Roger Mark",
    ]
    assert normalized.doi == "10.13026/dp1f-ex47"
    assert normalized.license == "odc-by-1-0"
    assert normalized.license_verified is False
    assert normalized.url == "https://physionet.org/content/mimic-iv-demo/2.2/"
    assert normalized.date_published == "2023-01-01T00:00:00Z"
    assert normalized.subjects == ["clinical", "critical care", "demo"]
    assert normalized.file_formats == []
    assert normalized.access_level == "open"
    assert normalized.raw_metadata == project
    assert normalized.raw_metadata is project


def test_normalize_falls_back_to_slug_only_url_when_version_absent() -> None:
    project = dict(_load("physionet_project.json"))
    del project["version"]
    connector = _connector(mock.Mock())

    normalized = connector._normalize_record(project)

    assert normalized.url == "https://physionet.org/content/mimic-iv-demo/"


def test_normalize_restricted_project_sets_credentialed_access_level() -> None:
    restricted = _load("physionet_projects_search.json")[1]
    connector = _connector(mock.Mock())

    normalized = connector._normalize_record(restricted)

    assert normalized.access_level == "credentialed"
    assert normalized.license == "physionet-credentialed"


def test_normalize_reraises_mapping_failure_as_normalization_error() -> None:
    connector = _connector(mock.Mock())

    # Missing the "title" key -> KeyError during mapping.
    with pytest.raises(NormalizationError):
        connector._normalize_record({"slug": "orphan"})
