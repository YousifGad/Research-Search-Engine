"""Connector for data.gov, the US federal open data catalog (CKAN-backed)."""

from ..ckan_portal_connector import CkanPortalConnector


class DataGovConnector(CkanPortalConnector):
    """Search data.gov's federated CKAN catalog."""

    source_name = "data_gov"
    portal_base_url = "https://catalog.data.gov"
