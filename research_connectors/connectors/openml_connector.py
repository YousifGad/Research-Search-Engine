"""Connector for the OpenML JSON API (https://www.openml.org/api/v1/json/data).

Only OpenML-specific request building and response mapping live here. All HTTP
mechanics — rate limiting, retries, and backoff — are inherited from
:class:`BaseDatasetConnector`.
"""

from typing import Any, List, Optional
from urllib.parse import quote

from ..base import BaseDatasetConnector
from ..diagnostics import SearchOutcome
from ..exceptions import APIRequestError, NormalizationError, RecordNotFoundError
from ..query import search_candidates
from ..schema import NormalizedDatasetRecord


class OpenMlConnector(BaseDatasetConnector):
    """Search OpenML datasets and return normalized dataset records."""

    source_name = "openml"

    #: Search endpoint, returns a list of dataset summaries.
    _SEARCH_URL = "https://www.openml.org/api/v1/json/data/list"
    #: Single-dataset description endpoint, base URL without the trailing id.
    _DESCRIPTION_URL = "https://www.openml.org/api/v1/json/data"
    #: Datasets pulled for a client-side scan. OpenML publishes on the order of
    #: 6,500 datasets, so this covers the catalogue with one request; when it
    #: does not, the shortfall is reported rather than hidden.
    _SCAN_LIMIT = 10000

    def search_datasets(
        self, query: str, max_results: int = 25
    ) -> List[NormalizedDatasetRecord]:
        """Search OpenML datasets for ``query``.

        OpenML's only server-side filter, ``data_name``, matches a dataset
        name *exactly* — "student" finds nothing even though datasets with
        "student" in their names exist — so it is tried first as a fast path
        and a client-side scan of the catalogue backs it up. ``data_name`` is
        a URL path segment, not a query string parameter: sending it as
        ``?data_name=...`` is silently ignored and returns the default
        unfiltered listing instead of erroring.
        """
        exact = self._exact_name_match(query, max_results)
        if exact is None:
            no_match_detail = (
                "exact data_name match returned HTTP 412 (OpenML's "
                "no-results signal); fell back to a client-side scan"
            )
        elif exact:
            return self._note_search(
                query,
                exact,
                strategy="server",
                detail="exact data_name match",
            )
        else:
            no_match_detail = "exact data_name match returned nothing"

        datasets = self._scan_catalogue()
        if datasets is None:
            # The scan itself hit OpenML's 412 envelope. Reporting that as an
            # empty catalogue would hide the difference between "OpenML has
            # nothing" and "OpenML refused the request".
            return self._note_search(
                query,
                [],
                strategy="client",
                outcome=SearchOutcome.SOURCE_REPORTED_NO_MATCH,
                detail=f"{no_match_detail}; the catalogue scan also returned HTTP 412",
            )

        # The list endpoint reports no total, so a full page is the only signal
        # that the catalogue may extend past the window.
        window_exhausted = len(datasets) < self._SCAN_LIMIT
        found = search_candidates(
            datasets,
            query,
            lambda dataset: str(dataset.get("name", "")),
            max_results=max_results,
        )
        records = [self._normalize_record(dataset) for dataset in found.ranked]
        outcome = (
            SearchOutcome.SCAN_WINDOW_TOO_SMALL
            if not records and not window_exhausted
            else None
        )
        return self._note_search(
            query,
            records,
            strategy="client",
            outcome=outcome,
            candidates_scanned=found.scanned,
            corpus_size=found.scanned if window_exhausted else None,
            matches_before_truncation=found.matches,
            partial_matches=found.partial_matches,
            detail=(
                f"{no_match_detail}; only dataset names are searchable "
                f"in the list response; terms={found.terms}"
            ),
        )

    def _exact_name_match(
        self, query: str, max_results: int
    ) -> Optional[List[NormalizedDatasetRecord]]:
        """Try OpenML's exact ``data_name`` filter.

        Returns the matching records, an empty list when the filter matched
        nothing, or ``None`` when OpenML signalled "no results" with its HTTP
        412 error envelope — a distinction the caller records, so a swallowed
        412 never looks like an ordinary empty response.
        """
        url = f"{self._SEARCH_URL}/data_name/{quote(query, safe='')}"
        try:
            response = self._request_with_rate_limit("GET", url)
        except APIRequestError as exc:
            if exc.status_code == 412:
                return None
            raise
        datasets = self._parse_json(response)["data"]["dataset"]
        return [self._normalize_record(ds) for ds in datasets[:max_results]]

    def _scan_catalogue(self) -> Optional[List[dict[str, Any]]]:
        """Fetch a wide page of the dataset catalogue for client-side matching.

        Returns ``None`` when OpenML answers with its HTTP 412 envelope, so the
        caller can report that signal rather than an indistinguishable empty
        catalogue.
        """
        url = f"{self._SEARCH_URL}/limit/{self._SCAN_LIMIT}"
        try:
            response = self._request_with_rate_limit("GET", url)
        except APIRequestError as exc:
            if exc.status_code == 412:
                return None
            raise
        datasets: List[dict[str, Any]] = self._parse_json(response)["data"]["dataset"]
        return datasets

    def get_dataset_by_id(self, source_record_id: str) -> NormalizedDatasetRecord:
        """Fetch a single OpenML dataset, raising on a missing record.

        Unwraps ``data_set_description`` from the response envelope before
        normalizing, so :meth:`_normalize_record` sees one input shape for
        both the search and get-by-id paths.
        """
        url = f"{self._DESCRIPTION_URL}/{source_record_id}"
        try:
            response = self._request_with_rate_limit("GET", url)
        except APIRequestError as exc:
            if exc.status_code == 404:
                raise RecordNotFoundError(
                    f"{self.source_name} record {source_record_id!r} not found"
                ) from exc
            raise
        raw_record = self._parse_json(response)["data_set_description"]
        return self._normalize_record(raw_record)

    def _normalize_record(
        self, raw_record: dict[str, Any]
    ) -> NormalizedDatasetRecord:
        """Map one OpenML dataset dict into a :class:`NormalizedDatasetRecord`.

        ``raw_metadata`` holds the untouched dict and ``license_verified`` is
        always ``False`` — OpenML licenses are user-supplied and frequently
        missing or wrong. ``doi`` is always ``None`` since OpenML does not
        assign DOIs. Search-list items key the dataset id as ``did`` while the
        single-dataset description keys it as ``id``, so both are checked.
        ``creator`` comes back as a plain string for a single creator, a list
        for multiple, or absent entirely, so all three shapes are handled.
        Tags are keyed ``tag`` (singular) in OpenML's response, not ``tags``.
        """
        try:
            record_id = str(raw_record.get("id") or raw_record.get("did"))
            creator = raw_record.get("creator")
            if isinstance(creator, list):
                authors = [str(name).strip() for name in creator]
            elif creator:
                authors = [name.strip() for name in creator.split(",")]
            else:
                authors = []
            return NormalizedDatasetRecord(
                source_name=self.source_name,
                source_record_id=record_id,
                title=raw_record["name"],
                description=raw_record.get("description"),
                authors=authors,
                doi=None,
                license=raw_record.get("licence"),
                license_verified=False,
                url=f"https://www.openml.org/d/{record_id}",
                date_published=raw_record.get("upload_date"),
                subjects=list(raw_record.get("tag", [])),
                file_formats=[raw_record["format"].lower()],
                raw_metadata=raw_record,
            )
        except (KeyError, TypeError) as exc:
            raise NormalizationError(
                f"{self.source_name}: could not normalize record: {exc}"
            ) from exc
