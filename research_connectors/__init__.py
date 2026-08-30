"""Public API for the research_connectors package.

One import surface for the normalized record schema, the abstract base class,
the shared rate limiter, optional injected credentials, the connector
exception hierarchy, search diagnostics, the client-side query matcher, the
cross-source aggregator, the two shared portal base classes, and all ten
dataset-source connectors.
"""

from .aggregator import (
    DEFAULT_CONNECTOR_CLASSES,
    AggregatedSearch,
    DatasetAggregator,
    SourceOutcome,
)
from .base import BaseDatasetConnector
from .ckan_portal_connector import CkanPortalConnector
from .connectors import (
    CdcDataConnector,
    DataGovConnector,
    EurostatConnector,
    HarvardDataverseConnector,
    NasaEarthdataConnector,
    OpenMlConnector,
    PhysioNetConnector,
    Re3dataConnector,
    WorldBankConnector,
    ZenodoConnector,
)
from .credentials import SourceCredentials
from .diagnostics import (
    SearchDiagnostics,
    SearchOutcome,
    SearchResult,
)
from .exceptions import (
    APIRequestError,
    AccessRestrictedError,
    AuthenticationRequiredError,
    ConnectorError,
    NormalizationError,
    RateLimitExceededError,
    RecordNotFoundError,
)
from .query import ClientSideSearch, match_score, query_terms, search_candidates
from .rate_limiter import RateLimiter
from .schema import NormalizedDatasetRecord
from .socrata_portal_connector import SocrataPortalConnector

__all__ = [
    "NormalizedDatasetRecord",
    "BaseDatasetConnector",
    "RateLimiter",
    "SourceCredentials",
    "SearchOutcome",
    "SearchDiagnostics",
    "SearchResult",
    "DatasetAggregator",
    "AggregatedSearch",
    "SourceOutcome",
    "DEFAULT_CONNECTOR_CLASSES",
    "ClientSideSearch",
    "search_candidates",
    "match_score",
    "query_terms",
    "CkanPortalConnector",
    "SocrataPortalConnector",
    "ConnectorError",
    "APIRequestError",
    "RateLimitExceededError",
    "RecordNotFoundError",
    "NormalizationError",
    "AuthenticationRequiredError",
    "AccessRestrictedError",
    "EurostatConnector",
    "HarvardDataverseConnector",
    "Re3dataConnector",
    "WorldBankConnector",
    "ZenodoConnector",
    "DataGovConnector",
    "CdcDataConnector",
    "NasaEarthdataConnector",
    "PhysioNetConnector",
    "OpenMlConnector",
]
