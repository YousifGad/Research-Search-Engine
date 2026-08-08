"""Public connector classes for every supported dataset source."""

from .eurostat_connector import EurostatConnector
from .harvard_dataverse_connector import HarvardDataverseConnector
from .re3data_connector import Re3dataConnector
from .world_bank_connector import WorldBankConnector
from .zenodo_connector import ZenodoConnector

__all__ = [
    "EurostatConnector",
    "HarvardDataverseConnector",
    "Re3dataConnector",
    "WorldBankConnector",
    "ZenodoConnector",
]
