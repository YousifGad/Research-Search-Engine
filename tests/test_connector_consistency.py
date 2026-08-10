"""Cross-connector consistency tests.

Proves the ten connectors share one shape: each is a fully-implemented
:class:`BaseDatasetConnector` subclass with a unique source name, and each
normalizes its saved sample response into :class:`NormalizedDatasetRecord`
instances (with credentials=None, proving unauthenticated mode works and
license_verified never comes back True in Phase 1/2). Also guards the core
design constraint that throttling and retry logic live only in ``base.py``
and ``rate_limiter.py``, and that the two shared portal base classes
(``CkanPortalConnector``, ``SocrataPortalConnector``) are actually reused by
their Phase 2 subclasses rather than duplicated.
"""

import json
from pathlib import Path
from typing import List, Tuple, Type
from unittest import mock

import pytest
import requests

from research_connectors import (
    BaseDatasetConnector,
    CdcDataConnector,
    CkanPortalConnector,
    DataGovConnector,
    EurostatConnector,
    HarvardDataverseConnector,
    NasaEarthdataConnector,
    OpenMlConnector,
    PhysioNetConnector,
    Re3dataConnector,
    SocrataPortalConnector,
    WorldBankConnector,
    ZenodoConnector,
)
from research_connectors.rate_limiter import RateLimiter
from research_connectors.schema import NormalizedDatasetRecord

_FIXTURES = Path(__file__).parent / "fixtures"
_SOURCE_DIR = Path(__file__).resolve().parent.parent / "research_connectors"

#: Each connector class paired with the saved search response it consumes.
CONNECTOR_FIXTURES: List[Tuple[Type[BaseDatasetConnector], str]] = [
    (ZenodoConnector, "zenodo_search.json"),
    (HarvardDataverseConnector, "harvard_dataverse_search.json"),
    (Re3dataConnector, "re3data_repositories.xml"),
    (WorldBankConnector, "world_bank_search.json"),
    (EurostatConnector, "eurostat_dataflows.xml"),
    (DataGovConnector, "data_gov_package_search.json"),
    (CdcDataConnector, "cdc_catalog_search.json"),
    (NasaEarthdataConnector, "nasa_collections_search.json"),
    (PhysioNetConnector, "physionet_projects_search.json"),
    (OpenMlConnector, "openml_data_list.json"),
]

CONNECTOR_CLASSES: List[Type[BaseDatasetConnector]] = [
    cls for cls, _ in CONNECTOR_FIXTURES
]


def _fixture_response(name: str) -> mock.Mock:
    """A mocked 200 response exposing a fixture as both bytes and JSON."""
    raw = (_FIXTURES / name).read_bytes()
    resp = mock.Mock()
    resp.status_code = 200
    resp.content = raw
    try:
        resp.json.return_value = json.loads(raw)
    except ValueError:
        resp.json.side_effect = ValueError("fixture is not JSON")
    return resp


def _connector(
    cls: Type[BaseDatasetConnector], response: mock.Mock
) -> BaseDatasetConnector:
    """Instantiate ``cls`` unauthenticated, with a mocked session/rate limiter."""
    connector = cls(
        rate_limiter=mock.Mock(spec=RateLimiter),
        sleep_func=lambda s: None,
        credentials=None,
    )
    connector.session = mock.Mock(spec=requests.Session)
    connector.session.request = mock.Mock(return_value=response)
    return connector


def test_all_connectors_subclass_base_with_unique_nonempty_source_name() -> None:
    source_names: List[str] = []
    for cls in CONNECTOR_CLASSES:
        assert issubclass(cls, BaseDatasetConnector)
        assert isinstance(cls.source_name, str)
        assert cls.source_name  # non-empty
        source_names.append(cls.source_name)
    assert len(set(source_names)) == len(source_names)  # all unique


@pytest.mark.parametrize("cls", CONNECTOR_CLASSES)
def test_connector_is_fully_implemented_and_instantiable(
    cls: Type[BaseDatasetConnector],
) -> None:
    # No abstract methods remain, so the class can be instantiated.
    assert cls.__abstractmethods__ == frozenset()
    for method_name in ("search_datasets", "get_dataset_by_id", "_normalize_record"):
        assert callable(getattr(cls, method_name))
    assert isinstance(cls(), cls)


@pytest.mark.parametrize("cls, fixture", CONNECTOR_FIXTURES)
def test_search_yields_wellformed_normalized_records(
    cls: Type[BaseDatasetConnector], fixture: str
) -> None:
    connector = _connector(cls, _fixture_response(fixture))

    # An empty query passes each connector's client-side name filter, so every
    # connector returns the full contents of its saved sample response.
    results = connector.search_datasets("")

    assert results  # every fixture yields at least one record
    for record in results:
        assert isinstance(record, NormalizedDatasetRecord)
        assert record.source_name == cls.source_name
        assert record.source_record_id
        assert record.title
        assert record.url


def test_time_sleep_only_defined_in_base_and_rate_limiter() -> None:
    offenders = {
        path.name
        for path in _SOURCE_DIR.rglob("*.py")
        if "time.sleep" in path.read_text()
    }
    assert offenders == {"base.py", "rate_limiter.py"}


def test_portal_backed_connectors_reuse_the_shared_portal_base_classes() -> None:
    assert issubclass(DataGovConnector, CkanPortalConnector)
    assert issubclass(CdcDataConnector, SocrataPortalConnector)


def test_no_fixture_produces_a_record_claiming_a_verified_license() -> None:
    for cls, fixture in CONNECTOR_FIXTURES:
        connector = _connector(cls, _fixture_response(fixture))
        for record in connector.search_datasets(""):
            assert record.license_verified is False
