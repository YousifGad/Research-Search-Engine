"""Connector for CDC's open data portal (https://data.cdc.gov), Socrata-backed."""

from ..socrata_portal_connector import SocrataPortalConnector


class CdcDataConnector(SocrataPortalConnector):
    """Search CDC's Socrata-backed open data portal."""

    source_name = "cdc"
    portal_base_url = "https://data.cdc.gov"
