"""Tests for DataGovConnector, driven by saved sample responses only."""

import json
from pathlib import Path
from typing import Any
from unittest import mock

import requests

from research_connectors.ckan_portal_connector import CkanPortalConnector
from research_connectors.connectors.data_gov_connector import DataGovConnector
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


def _connector(session_request: Any) -> DataGovConnector:
    connector = DataGovConnector(
        rate_limiter=mock.Mock(spec=RateLimiter), sleep_func=lambda s: None
    )
    connector.session = mock.Mock(spec=requests.Session)
    connector.session.request = session_request
    return connector


def test_class_attributes() -> None:
    assert issubclass(DataGovConnector, CkanPortalConnector)
    assert DataGovConnector.source_name == "data_gov"
    assert DataGovConnector.portal_base_url == "https://catalog.data.gov"


def test_search_returns_normalized_records_via_inherited_logic() -> None:
    request = mock.Mock(
        return_value=_response(200, _load("data_gov_package_search.json"))
    )
    connector = _connector(request)

    results = connector.search_datasets("bridge")

    args, kwargs = request.call_args
    assert args[0] == "GET"
    assert args[1] == "https://catalog.data.gov/api/3/action/package_search"
    assert kwargs["params"] == {"q": "bridge", "rows": 25}
    assert len(results) == 1
    assert isinstance(results[0], NormalizedDatasetRecord)
    assert results[0].source_name == "data_gov"
    assert results[0].source_record_id == "b2c3d4e5-0000-0000-0000-000000000002"
    assert results[0].publishing_agency == "Department of Transportation"
    assert results[0].license_verified is False
    assert results[0].license is None


def test_get_dataset_by_id_returns_normalized_record_via_inherited_logic() -> None:
    request = mock.Mock(
        return_value=_response(200, _load("data_gov_package_show.json"))
    )
    connector = _connector(request)

    record = connector.get_dataset_by_id("b2c3d4e5-0000-0000-0000-000000000002")

    args, kwargs = request.call_args
    assert args[0] == "GET"
    assert args[1] == "https://catalog.data.gov/api/3/action/package_show"
    assert kwargs["params"] == {"id": "b2c3d4e5-0000-0000-0000-000000000002"}
    assert record.source_record_id == "b2c3d4e5-0000-0000-0000-000000000002"
    assert record.title == "National Bridge Inventory"
    assert record.publishing_agency == "Department of Transportation"
    assert record.license is None
    assert record.license_verified is False


def test_rate_limiter_default_registered_for_data_gov() -> None:
    limiter = RateLimiter.default_for("data_gov")
    assert limiter.max_requests_per_minute == 60
