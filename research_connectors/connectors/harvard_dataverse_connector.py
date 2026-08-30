"""Connector for the Harvard Dataverse APIs (https://dataverse.harvard.edu).

Only Harvard-Dataverse-specific request building and response mapping live
here. All HTTP mechanics — rate limiting, retries, and backoff — are inherited
from :class:`BaseDatasetConnector`.

Harvard answers the search API and the native dataset API with two entirely
different record shapes, so :meth:`_normalize_record` detects which one it was
handed and maps both onto the same normalized record.
"""

from typing import Any, List, Optional

from ..base import BaseDatasetConnector
from ..exceptions import APIRequestError, NormalizationError, RecordNotFoundError
from ..schema import NormalizedDatasetRecord


class HarvardDataverseConnector(BaseDatasetConnector):
    """Search Harvard Dataverse and return normalized dataset records."""

    source_name = "harvard_dataverse"

    #: Search endpoint; results live under ``data.items``.
    _SEARCH_URL = "https://dataverse.harvard.edu/api/search"
    #: Single-dataset endpoint; the record lives under ``data``.
    _DATASET_URL = "https://dataverse.harvard.edu/api/datasets/:persistentId"

    def search_datasets(
        self, query: str, max_results: int = 25
    ) -> List[NormalizedDatasetRecord]:
        """Search Harvard Dataverse datasets for ``query``.

        Dataverse ranks by relevance and ORs the query terms, so a long query
        widens rather than narrows the result set; ``sort``/``order`` are sent
        explicitly so ranking does not depend on the server-side default.
        """
        response = self._request_with_rate_limit(
            "GET",
            self._SEARCH_URL,
            params={
                "q": query,
                "type": "dataset",
                "per_page": max_results,
                "sort": "score",
                "order": "desc",
            },
        )
        items = self._parse_json(response).get("data", {}).get("items", [])
        records = [self._normalize_record(item) for item in items]
        return self._note_search(
            query,
            records,
            strategy="server",
            detail="Dataverse ORs query terms and ranks by relevance",
        )

    def get_dataset_by_id(self, source_record_id: str) -> NormalizedDatasetRecord:
        """Fetch a single dataset by its persistent identifier.

        ``source_record_id`` is the Dataverse ``persistentId`` (e.g. a DOI).
        Raises :class:`RecordNotFoundError` when the source returns a 404.
        """
        try:
            response = self._request_with_rate_limit(
                "GET",
                self._DATASET_URL,
                params={"persistentId": source_record_id},
            )
        except APIRequestError as exc:
            if exc.status_code == 404:
                raise RecordNotFoundError(
                    f"{self.source_name} record {source_record_id!r} not found"
                ) from exc
            raise
        return self._normalize_record(self._parse_json(response)["data"])

    def _normalize_record(
        self, raw_record: dict[str, Any]
    ) -> NormalizedDatasetRecord:
        """Map one Harvard Dataverse record dict into a NormalizedDatasetRecord.

        Handles both response shapes. A search item is flat and carries
        ``global_id``/``name``/``url``; a native dataset record carries none of
        those and nests its citation metadata under ``latestVersion``.
        ``raw_metadata`` holds the untouched record dict either way, and
        ``license_verified`` is always ``False``.
        """
        if "latestVersion" in raw_record:
            return self._normalize_native_record(raw_record)
        try:
            global_id = raw_record["global_id"]
            return NormalizedDatasetRecord(
                source_name=self.source_name,
                source_record_id=global_id,
                title=raw_record["name"],
                description=raw_record.get("description"),
                authors=list(raw_record.get("authors", [])),
                doi=global_id,
                license=None,
                license_verified=False,
                url=raw_record["url"],
                date_published=raw_record.get("published_at"),
                subjects=list(raw_record.get("subjects", [])),
                file_formats=list(raw_record.get("fileFormats", [])),
                raw_metadata=raw_record,
                publishing_agency=raw_record.get("name_of_dataverse"),
            )
        except (KeyError, TypeError) as exc:
            raise NormalizationError(
                f"{self.source_name}: could not normalize record: {exc}"
            ) from exc

    def _normalize_native_record(
        self, raw_record: dict[str, Any]
    ) -> NormalizedDatasetRecord:
        """Map a native ``/api/datasets`` payload into a normalized record.

        The native shape has no top-level title, author, or landing URL: those
        live in ``latestVersion.metadataBlocks.citation.fields``, a list of
        typed field objects. Unlike the search shape it *does* carry a
        structured license, which is passed through as its SPDX identifier
        (still unverified — ``license_verified`` stays ``False``).
        """
        try:
            version = raw_record.get("latestVersion") or {}
            fields = self._citation_fields(version)
            global_id = version.get("datasetPersistentId") or (
                f"{raw_record['protocol']}:{raw_record['authority']}"
                f"/{raw_record['identifier']}"
            )
            license_info = version.get("license") or {}
            title = self._primitive(fields, "title")
            if not title:
                raise NormalizationError(
                    f"{self.source_name}: native record {global_id!r} has no title"
                )
            return NormalizedDatasetRecord(
                source_name=self.source_name,
                source_record_id=global_id,
                title=title,
                description=self._compound_values(
                    fields, "dsDescription", "dsDescriptionValue"
                ) or None,
                authors=self._compound_list(fields, "author", "authorName"),
                doi=global_id,
                license=(
                    license_info.get("rightsIdentifier") or license_info.get("name")
                ),
                license_verified=False,
                url=raw_record.get("persistentUrl")
                or f"https://doi.org/{global_id.removeprefix('doi:')}",
                date_published=raw_record.get("publicationDate"),
                subjects=self._controlled_vocabulary(fields, "subject"),
                file_formats=self._file_formats(version),
                raw_metadata=raw_record,
                publishing_agency=raw_record.get("publisher"),
            )
        except (KeyError, TypeError) as exc:
            raise NormalizationError(
                f"{self.source_name}: could not normalize record: {exc}"
            ) from exc

    def _citation_fields(self, version: dict[str, Any]) -> dict[str, Any]:
        """Index the citation metadata block's fields by ``typeName``."""
        blocks = version.get("metadataBlocks") or {}
        citation = blocks.get("citation") or {}
        return {
            field["typeName"]: field.get("value")
            for field in citation.get("fields", [])
            if "typeName" in field
        }

    def _primitive(self, fields: dict[str, Any], type_name: str) -> Optional[str]:
        """Return a single-valued primitive citation field as a string."""
        value = fields.get(type_name)
        return value if isinstance(value, str) else None

    def _controlled_vocabulary(
        self, fields: dict[str, Any], type_name: str
    ) -> List[str]:
        """Return a controlled-vocabulary field, which is a plain string list."""
        value = fields.get(type_name)
        return [str(item) for item in value] if isinstance(value, list) else []

    def _compound_list(
        self, fields: dict[str, Any], type_name: str, subfield: str
    ) -> List[str]:
        """Pull one subfield out of every entry of a compound citation field.

        A compound field is a list of dicts keyed by subfield name, each value
        being another field object whose ``value`` holds the text.
        """
        value = fields.get(type_name)
        if not isinstance(value, list):
            return []
        extracted = []
        for entry in value:
            if not isinstance(entry, dict):
                continue
            text = (entry.get(subfield) or {}).get("value")
            if text:
                extracted.append(str(text))
        return extracted

    def _compound_values(
        self, fields: dict[str, Any], type_name: str, subfield: str
    ) -> str:
        """Join every value of a compound field into one string."""
        return "\n\n".join(self._compound_list(fields, type_name, subfield))

    def _file_formats(self, version: dict[str, Any]) -> List[str]:
        """Collect distinct file extensions from a version's file list."""
        formats: List[str] = []
        for entry in version.get("files", []):
            filename = (entry.get("dataFile") or {}).get("filename", "")
            if "." not in filename:
                continue
            extension = filename.rsplit(".", 1)[1].lower()
            if extension not in formats:
                formats.append(extension)
        return formats
