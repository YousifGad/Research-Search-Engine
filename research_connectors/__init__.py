"""Public API for the research_connectors package.

One import surface for the normalized record schema, the abstract base class,
the shared rate limiter, the connector exception hierarchy, and all five
dataset-source connectors.
"""

from .base import BaseDatasetConnector
from .connectors import (
    EurostatConnector,
    HarvardDataverseConnector,
    Re3dataConnector,
    WorldBankConnector,
    ZenodoConnector,
)
from .exceptions import (
    APIRequestError,
    ConnectorError,
    NormalizationError,
    RateLimitExceededError,
    RecordNotFoundError,
)
from .rate_limiter import RateLimiter
from .schema import NormalizedDatasetRecord

__all__ = [
    "NormalizedDatasetRecord",
    "BaseDatasetConnector",
    "RateLimiter",
    "ConnectorError",
    "APIRequestError",
    "RateLimitExceededError",
    "RecordNotFoundError",
    "NormalizationError",
    "EurostatConnector",
    "HarvardDataverseConnector",
    "Re3dataConnector",
    "WorldBankConnector",
    "ZenodoConnector",
]
