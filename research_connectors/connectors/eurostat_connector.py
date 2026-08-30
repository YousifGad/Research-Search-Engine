"""Connector for the Eurostat SDMX dissemination API (https://ec.europa.eu/eurostat).

Eurostat publishes its catalogue as SDMX 2.1 ``Dataflow`` structures, so this
connector parses the namespaced SDMX XML with :mod:`xml.etree.ElementTree` into
plain dicts before normalizing them. All SDMX-specific logic — namespace
handling and ``Dataflow``/``Name``/``Description`` extraction — is contained in
this connector's private methods; none of it leaks into
:class:`BaseDatasetConnector`. All HTTP mechanics — rate limiting, retries, and
backoff — are inherited from the base class.
"""

import xml.etree.ElementTree as ET
from typing import Any, List, Optional

from ..base import BaseDatasetConnector
from ..exceptions import NormalizationError, RecordNotFoundError
from ..query import joined_text, search_candidates
from ..schema import NormalizedDatasetRecord


class EurostatConnector(BaseDatasetConnector):
    """Search Eurostat dataflows and return normalized dataset records."""

    source_name = "eurostat"

    #: Dataflow catalogue endpoint; ``all`` returns every ESTAT dataflow.
    _SEARCH_URL = (
        "https://ec.europa.eu/eurostat/api/dissemination/sdmx/2.1/dataflow/ESTAT/all"
    )
    #: Single-dataflow endpoint; the dataset code is appended as a path segment.
    _DATAFLOW_URL = (
        "https://ec.europa.eu/eurostat/api/dissemination/sdmx/2.1/dataflow/ESTAT"
    )
    #: Canonical human-facing landing page, formatted with the dataflow id.
    _LANDING_URL = (
        "https://ec.europa.eu/eurostat/databrowser/view/{id}/default/table"
    )

    #: SDMX 2.1 namespace prefixes used when querying the parsed XML tree.
    _NS = {
        "mes": "http://www.sdmx.org/resources/sdmxml/schemas/v2_1/message",
        "str": "http://www.sdmx.org/resources/sdmxml/schemas/v2_1/structure",
        "com": "http://www.sdmx.org/resources/sdmxml/schemas/v2_1/common",
    }
    #: Fully-qualified ``xml:lang`` attribute name for localized text elements.
    _XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"

    def search_datasets(
        self, query: str, max_results: int = 25
    ) -> List[NormalizedDatasetRecord]:
        """Search Eurostat dataflows for ``query``.

        The SDMX dataflow endpoint returns the whole catalogue with no
        free-text search, so dataflows are ranked client-side on how many
        query terms each one's name and description carries. The response is
        the entire catalogue, so the scan window is never the limiting factor
        here — an empty result means nothing in Eurostat matches.
        """
        response = self._request_with_rate_limit("GET", self._SEARCH_URL)
        dataflows = self._parse_dataflows(response.content)
        found = search_candidates(
            dataflows,
            query,
            lambda dataflow: joined_text(
                dataflow.get("name"), dataflow.get("description")
            ),
            max_results=max_results,
        )
        records = [self._normalize_record(dataflow) for dataflow in found.ranked]
        return self._note_search(
            query,
            records,
            strategy="client",
            candidates_scanned=found.scanned,
            corpus_size=found.scanned,
            matches_before_truncation=found.matches,
            partial_matches=found.partial_matches,
            detail=f"terms={found.terms}",
        )

    def get_dataset_by_id(self, source_record_id: str) -> NormalizedDatasetRecord:
        """Fetch a single Eurostat dataflow by its dataset code.

        Raises :class:`RecordNotFoundError` when the response contains no
        matching dataflow.
        """
        url = f"{self._DATAFLOW_URL}/{source_record_id}"
        response = self._request_with_rate_limit("GET", url)
        dataflows = self._parse_dataflows(response.content)
        if not dataflows:
            raise RecordNotFoundError(
                f"{self.source_name} record {source_record_id!r} not found"
            )
        return self._normalize_record(dataflows[0])

    def _parse_xml(self, payload: bytes) -> ET.Element:
        """Parse a raw SDMX XML payload, translating parse errors."""
        try:
            return ET.fromstring(payload)
        except ET.ParseError as exc:
            raise NormalizationError(
                f"{self.source_name}: could not parse XML response: {exc}"
            ) from exc

    def _localized_text(self, element: ET.Element, tag: str) -> Optional[str]:
        """Return the English (or first available) ``com:{tag}`` child text."""
        candidates = element.findall(f"com:{tag}", self._NS)
        if not candidates:
            return None
        for candidate in candidates:
            if candidate.get(self._XML_LANG) == "en":
                return candidate.text
        return candidates[0].text

    def _parse_dataflow(self, element: ET.Element) -> dict[str, Any]:
        """Extract a single SDMX ``str:Dataflow`` element into a plain dict."""
        return {
            "id": element.get("id"),
            "name": self._localized_text(element, "Name"),
            "description": self._localized_text(element, "Description"),
        }

    def _parse_dataflows(self, payload: bytes) -> List[dict[str, Any]]:
        """Parse an SDMX structure response into one dict per ``Dataflow``."""
        root = self._parse_xml(payload)
        return [
            self._parse_dataflow(element)
            for element in root.findall(".//str:Dataflow", self._NS)
        ]

    def _normalize_record(
        self, raw_record: dict[str, Any]
    ) -> NormalizedDatasetRecord:
        """Map one parsed Eurostat dataflow dict into a NormalizedDatasetRecord.

        ``raw_metadata`` holds the parsed dataflow payload and
        ``license_verified`` is always ``False``. ``authors`` is always
        ``['Eurostat']`` and ``file_formats`` is always ``['tsv', 'json']``.
        """
        try:
            return NormalizedDatasetRecord(
                source_name=self.source_name,
                source_record_id=raw_record["id"],
                title=raw_record["name"],
                description=raw_record.get("description"),
                authors=["Eurostat"],
                doi=None,
                license=None,
                license_verified=False,
                url=self._LANDING_URL.format(id=raw_record["id"]),
                date_published=None,
                subjects=[],
                file_formats=["tsv", "json"],
                raw_metadata=raw_record,
            )
        except (KeyError, TypeError) as exc:
            raise NormalizationError(
                f"{self.source_name}: could not normalize record: {exc}"
            ) from exc
