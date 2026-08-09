"""Tests for the optional, injectable SourceCredentials type."""

import pytest

from research_connectors.credentials import SourceCredentials


def test_from_env_reads_both_env_vars(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CDC_TOKEN", "cdc-secret")
    monkeypatch.setenv("SOCRATA_APP_TOKEN", "socrata-secret")

    credentials = SourceCredentials.from_env("cdc")

    assert credentials.token == "cdc-secret"
    assert credentials.app_token == "socrata-secret"


def test_from_env_returns_none_fields_when_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CDC_TOKEN", raising=False)
    monkeypatch.delenv("SOCRATA_APP_TOKEN", raising=False)

    credentials = SourceCredentials.from_env("cdc")

    assert credentials.token is None
    assert credentials.app_token is None


def test_can_be_constructed_directly_with_explicit_values() -> None:
    credentials = SourceCredentials(token="t", app_token="a")

    assert credentials.token == "t"
    assert credentials.app_token == "a"
