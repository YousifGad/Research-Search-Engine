"""Tests for the shared connector exception hierarchy."""

import pytest

from research_connectors.exceptions import (
    AccessRestrictedError,
    APIRequestError,
    AuthenticationRequiredError,
    ConnectorError,
    NormalizationError,
    RateLimitExceededError,
    RecordNotFoundError,
)


@pytest.mark.parametrize(
    "exc",
    [
        APIRequestError("zenodo", 500, "https://zenodo.org/api/records"),
        RateLimitExceededError("too many requests"),
        RecordNotFoundError("missing"),
        NormalizationError("bad payload"),
        AuthenticationRequiredError("token required"),
        AccessRestrictedError("requires a signed Data Use Agreement"),
    ],
)
def test_every_subclass_is_catchable_as_connector_error(
    exc: ConnectorError,
) -> None:
    with pytest.raises(ConnectorError):
        raise exc


def test_api_request_error_stores_all_three_fields() -> None:
    error = APIRequestError("zenodo", 404, "https://zenodo.org/api/records/1")

    assert error.source_name == "zenodo"
    assert error.status_code == 404
    assert error.endpoint == "https://zenodo.org/api/records/1"


def test_api_request_error_message_contains_all_three_fields() -> None:
    error = APIRequestError("harvard_dataverse", 503, "https://example.org/api")
    message = str(error)

    assert "harvard_dataverse" in message
    assert "503" in message
    assert "https://example.org/api" in message
