"""Tests for CdcDataConnector, driven by saved sample responses only."""

import json
from pathlib import Path
from typing import Any
from unittest import mock

import requests

from research_connectors.connectors.cdc_connector import CdcDataConnector
from research_connectors.credentials import SourceCredentials
from research_connectors.rate_limiter import RateLimiter
from research_connectors.schema import NormalizedDatasetRecord
from research_connectors.socrata_portal_connector import SocrataPortalConnector

_FIXTURES = Path(__file__).parent / "fixtures"


def _load(name: str) -> Any:
    return json.loads((_FIXTURES / name).read_text())


def _response(status_code: int, payload: Any = None) -> mock.Mock:
    resp = mock.Mock()
    resp.status_code = status_code
    resp.json.return_value = payload
    return resp


def _connector(session_request: Any, **kwargs: Any) -> CdcDataConnector:
    kwargs.setdefault("rate_limiter", mock.Mock(spec=RateLimiter))
    kwargs.setdefault("sleep_func", lambda s: None)
    connector = CdcDataConnector(**kwargs)
    connector.session = mock.Mock(spec=requests.Session)
    connector.session.request = session_request
    return connector


def test_class_attributes() -> None:
    assert issubclass(CdcDataConnector, SocrataPortalConnector)
    assert CdcDataConnector.source_name == "cdc"
    assert CdcDataConnector.portal_base_url == "https://data.cdc.gov"


def test_rate_limiter_default_registered_for_cdc() -> None:
    limiter = RateLimiter.default_for("cdc")
    assert limiter.max_requests_per_minute == 30


def test_search_returns_normalized_records_via_inherited_logic() -> None:
    request = mock.Mock(
        return_value=_response(200, _load("cdc_catalog_search.json"))
    )
    connector = _connector(request)

    results = connector.search_datasets("vaccination")

    args, kwargs = request.call_args
    assert args[0] == "GET"
    assert args[1] == "https://api.us.socrata.com/api/catalog/v1"
    assert kwargs["params"] == {
        "domains": "data.cdc.gov",
        "q": "vaccination",
        "limit": 25,
    }
    assert "headers" not in kwargs
    assert len(results) == 1
    assert isinstance(results[0], NormalizedDatasetRecord)
    assert results[0].source_name == "cdc"
    assert results[0].source_record_id == "8xvq-p3r7"
    assert results[0].license_verified is False
    assert results[0].access_level == "open"


def test_search_without_app_token_uses_registry_default_rate_limiter() -> None:
    connector = CdcDataConnector()

    assert connector.rate_limiter.max_requests_per_minute == 30


def test_search_with_app_token_swaps_in_120_req_min_rate_limiter_and_header() -> None:
    request = mock.Mock(
        return_value=_response(200, _load("cdc_catalog_search.json"))
    )
    connector = _connector(
        request,
        rate_limiter=None,
        credentials=SourceCredentials(app_token="secret-token"),
    )

    connector.search_datasets("vaccination")

    _, kwargs = request.call_args
    assert kwargs["headers"] == {"X-App-Token": "secret-token"}
    assert connector.rate_limiter.max_requests_per_minute == 120
