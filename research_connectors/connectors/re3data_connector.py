"""Connector for the re3data repository registry (https://www.re3data.org).

re3data catalogues *repositories*, not individual datasets, so every record
this connector returns is flagged with ``raw_metadata['record_type'] ==
'repository'`` to let downstream consumers tell repository records apart from
dataset records.

The re3data API answers with XML, so this connector parses responses with
:mod:`xml.etree.ElementTree` into plain dicts before normalizing them. All HTTP
mechanics — rate limiting, retries, and backoff — are inherited from
:class:`BaseDatasetConnector`; only re3data-specific request building, XML
parsing, and response mapping live here.
"""

import xml.etree.ElementTree as ET
from typing import Any, List

from ..base import BaseDatasetConnector
from ..exceptions import APIRequestError, NormalizationError, RecordNotFoundError
from ..schema import NormalizedDatasetRecord


class Re3dataConnector(BaseDatasetConnector):
    """Search re3data and return normalized repository records."""

    source_name = "re3data"

    #: Repository search endpoint; returns a ``<list>`` of ``<repository>``.
    _SEARCH_URL = "https://www.re3data.org/api/beta/repositories"
    #: Single-repository endpoint; the id is appended as a path segment.
    _REPOSITORY_URL = "https://www.re3data.org/api/beta/repository"

    def search_datasets(
        self, query: str, max_results: int = 25
    ) -> List[NormalizedDatasetRecord]:
        """Search re3data repositories for ``query``.

        re3data ANDs every term in ``query``, so a long query narrows sharply:
        ``student`` returns repositories while ``student athlete academic
        performance`` returns none. Results are truncated to ``max_results``
        after parsing.
        """
        response = self._request_with_rate_limit(
            "GET", self._SEARCH_URL, params={"query": query}
        )
        repositories = self._parse_repositories(response.content)
        records = [
            self._normalize_record(repo) for repo in repositories[:max_results]
        ]
        return self._note_search(
            query,
            records,
            strategy="server",
            matches_before_truncation=len(repositories),
            detail="re3data ANDs every query term",
        )

    def get_dataset_by_id(self, source_record_id: str) -> NormalizedDatasetRecord:
        """Fetch a single re3data repository by its re3data id.

        Raises :class:`RecordNotFoundError` when the source returns a 404.
        """
        url = f"{self._REPOSITORY_URL}/{source_record_id}"
        try:
            response = self._request_with_rate_limit("GET", url)
        except APIRequestError as exc:
            if exc.status_code == 404:
                raise RecordNotFoundError(
                    f"{self.source_name} record {source_record_id!r} not found"
                ) from exc
            raise
        return self._normalize_record(self._parse_single_repository(response.content))

    def _parse_xml(self, payload: bytes) -> ET.Element:
        """Parse a raw XML payload, translating parse errors.

        The search endpoint answers with unprefixed tags, but the
        single-repository endpoint answers with every tag namespaced under
        ``r3d:``. Namespaces are stripped from every tag on the parsed tree so
        the same unprefixed lookups (``findtext("id")``, etc.) work against
        both.
        """
        try:
            root = ET.fromstring(payload)
        except ET.ParseError as exc:
            raise NormalizationError(
                f"{self.source_name}: could not parse XML response: {exc}"
            ) from exc
        for element in root.iter():
            if "}" in element.tag:
                element.tag = element.tag.split("}", 1)[1]
        return root

    def _parse_repository(self, element: ET.Element) -> dict[str, Any]:
        """Extract a single ``<repository>`` element into a plain dict.

        The search endpoint's ``<repository>`` elements use ``id``/``name``;
        the single-repository endpoint's use the re3data schema's
        ``re3data.orgIdentifier``/``repositoryName`` instead. Both are checked
        so either response shape normalizes the same way.
        """
        return {
            "id": element.findtext("id") or element.findtext("re3data.orgIdentifier"),
            "name": element.findtext("name") or element.findtext("repositoryName"),
            "description": element.findtext("description"),
            "repositoryURL": element.findtext("repositoryURL"),
            "subjects": [
                subject.text
                for subject in element.findall("subject")
                if subject.text is not None
            ],
        }

    def _parse_repositories(self, payload: bytes) -> List[dict[str, Any]]:
        """Parse a search response into one dict per ``<repository>``."""
        root = self._parse_xml(payload)
        return [self._parse_repository(el) for el in root.findall(".//repository")]

    def _parse_single_repository(self, payload: bytes) -> dict[str, Any]:
        """Parse a single-repository response into one dict."""
        root = self._parse_xml(payload)
        element = root if root.tag == "repository" else root.find(".//repository")
        if element is None:
            raise NormalizationError(
                f"{self.source_name}: no repository element in response"
            )
        return self._parse_repository(element)

    def _normalize_record(
        self, raw_record: dict[str, Any]
    ) -> NormalizedDatasetRecord:
        """Map one parsed re3data repository dict into a NormalizedDatasetRecord.

        Sets ``raw_metadata['record_type'] = 'repository'`` so downstream code
        can distinguish repository records from dataset records. Repositories
        carry no authors, doi, or file formats, so those are empty/``None``.
        ``license_verified`` is always ``False``.
        """
        try:
            raw_record["record_type"] = "repository"
            return NormalizedDatasetRecord(
                source_name=self.source_name,
                source_record_id=raw_record["id"],
                title=raw_record["name"],
                description=raw_record.get("description"),
                authors=[],
                doi=None,
                license=None,
                license_verified=False,
                url=raw_record["repositoryURL"],
                date_published=None,
                subjects=list(raw_record.get("subjects", [])),
                file_formats=[],
                raw_metadata=raw_record,
            )
        except (KeyError, TypeError) as exc:
            raise NormalizationError(
                f"{self.source_name}: could not normalize record: {exc}"
            ) from exc
