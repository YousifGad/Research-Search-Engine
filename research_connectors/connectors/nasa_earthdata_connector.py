"""Connector for NASA's CMR collection search
(https://cmr.earthdata.nasa.gov/search/collections.json).

CMR returns collections, not granules; collections are used as the
dataset-level unit here (granule-level retrieval is out of scope). Only
CMR-specific request building and response mapping live here. All HTTP
mechanics — rate limiting, retries, and backoff — are inherited from
:class:`BaseDatasetConnector`.
"""

from typing import Any, List

from ..base import BaseDatasetConnector
from ..exceptions import NormalizationError, RecordNotFoundError
from ..schema import NormalizedDatasetRecord


class NasaEarthdataConnector(BaseDatasetConnector):
    """Search NASA CMR collections and return normalized dataset records."""

    source_name = "nasa_earthdata"

    #: Base URL for both collection search and single-collection lookups.
    _BASE_URL = "https://cmr.earthdata.nasa.gov/search/collections.json"
    #: Human-facing concept landing page, used when an entry has no links.
    _CONCEPT_URL = "https://cmr.earthdata.nasa.gov/search/concepts/{id}.html"

    def search_datasets(
        self, query: str, max_results: int = 25
    ) -> List[NormalizedDatasetRecord]:
        """Search CMR collections for ``query``.

        CMR's ``keyword`` parameter ANDs its terms, so a multi-word query
        narrows hard and an empty result usually means the phrase, not the
        subject, is unmatched.
        """
        response = self._request_with_rate_limit(
            "GET",
            self._BASE_URL,
            params={"keyword": query, "page_size": max_results},
        )
        entries = self._parse_json(response).get("feed", {}).get("entry", [])
        records = [self._normalize_record(entry) for entry in entries]
        return self._note_search(
            query,
            records,
            strategy="server",
            detail="CMR ANDs every keyword term",
        )

    def get_dataset_by_id(self, source_record_id: str) -> NormalizedDatasetRecord:
        """Fetch a single CMR collection by its concept id.

        Raises :class:`RecordNotFoundError` when the response carries no
        matching entry.
        """
        response = self._request_with_rate_limit(
            "GET", self._BASE_URL, params={"concept_id": source_record_id}
        )
        entries = self._parse_json(response).get("feed", {}).get("entry", [])
        if not entries:
            raise RecordNotFoundError(
                f"{self.source_name} record {source_record_id!r} not found"
            )
        return self._normalize_record(entries[0])

    def _normalize_record(
        self, raw_record: dict[str, Any]
    ) -> NormalizedDatasetRecord:
        """Map one CMR collection entry into a :class:`NormalizedDatasetRecord`.

        ``raw_metadata`` holds the untouched entry dict and ``license_verified``
        is always ``False`` (CMR has no structured record-level license).
        ``access_level`` is ``'registration_required'`` when the entry's
        ``restriction_flag`` is truthy, else ``'open'`` — CMR search/metadata
        is always open and only file download needs Earthdata Login, which is
        out of scope, so this method never raises an auth exception.
        """
        try:
            entry_id = raw_record["id"]
            data_center = raw_record.get("data_center")
            links = raw_record.get("links") or []
            url = (
                links[0]["href"]
                if links
                else self._CONCEPT_URL.format(id=entry_id)
            )
            time_start = raw_record.get("time_start")
            time_end = raw_record.get("time_end")
            temporal_coverage = (
                f"{time_start}/{time_end}" if time_start and time_end else None
            )
            boxes = raw_record.get("boxes") or []
            doi_info = raw_record.get("doi") or {}
            return NormalizedDatasetRecord(
                source_name=self.source_name,
                source_record_id=entry_id,
                title=raw_record["title"],
                description=raw_record.get("summary"),
                authors=[data_center] if data_center else [],
                doi=doi_info.get("doi"),
                license=None,
                license_verified=False,
                url=url,
                date_published=time_start,
                file_formats=[],
                raw_metadata=raw_record,
                access_level=(
                    "registration_required"
                    if raw_record.get("restriction_flag")
                    else "open"
                ),
                spatial_coverage=boxes[0] if boxes else None,
                temporal_coverage=temporal_coverage,
            )
        except (KeyError, TypeError) as exc:
            raise NormalizationError(
                f"{self.source_name}: could not normalize record: {exc}"
            ) from exc
