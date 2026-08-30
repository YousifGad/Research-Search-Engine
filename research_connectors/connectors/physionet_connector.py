"""Connector for PhysioNet's published projects API
(https://physionet.org/api/v1/projects/published/).

That list endpoint is the only route PhysioNet exposes — there is no
per-project route — so both search and single-record lookup read from it and
select client-side. Projects that require a signed Data Use Agreement are
surfaced (not hidden) in search but blocked at :meth:`get_dataset_by_id`,
since no credentials object can satisfy a DUA programmatically. Only
PhysioNet-specific request building and response mapping live here; all HTTP
mechanics — rate limiting, retries, and backoff — are inherited from
:class:`BaseDatasetConnector`.
"""

from typing import Any, List, Optional

from ..base import BaseDatasetConnector
from ..exceptions import (
    AccessRestrictedError,
    NormalizationError,
    RecordNotFoundError,
)
from ..query import joined_text, search_candidates
from ..schema import NormalizedDatasetRecord

#: PhysioNet ``access_policy`` values mapped onto the normalized vocabulary.
#: Everything but ``Open`` needs a signed Data Use Agreement, credentialed
#: account, or author approval before any file can be read.
_ACCESS_LEVELS = {
    "open": "open",
    "restricted": "credentialed",
    "credentialed": "credentialed",
    "contributor review": "credentialed",
}


class PhysioNetConnector(BaseDatasetConnector):
    """Search PhysioNet projects and return normalized dataset records."""

    source_name = "physionet"

    #: The published-project list. PhysioNet exposes no per-project route, so
    #: this is the only endpoint the connector has.
    _BASE_URL = "https://physionet.org/api/v1/projects/published/"

    def search_datasets(
        self, query: str, max_results: int = 25
    ) -> List[NormalizedDatasetRecord]:
        """Search PhysioNet projects for ``query``.

        The endpoint ignores query parameters and always returns every
        published project, so projects are ranked client-side on how many
        query terms each one's title, abstract, and topics carry. The whole
        corpus is always in hand, so an empty result is never a scan-window
        problem.

        PhysioNet lists each *version* of a project separately; superseded
        versions are ranked below current ones rather than dropped, so no
        record is lost but a search does not fill up with old versions of one
        project. Projects needing a Data Use Agreement are included and
        flagged via ``access_level``, never excluded here.
        """
        projects = self._published_projects()
        found = search_candidates(
            self._latest_versions_first(projects),
            query,
            lambda project: joined_text(
                project.get("title"),
                project.get("short_description"),
                project.get("abstract"),
                project.get("topics"),
            ),
            max_results=max_results,
        )
        records = [self._normalize_record(project) for project in found.ranked]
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
        """Fetch a single PhysioNet project by ``slug`` or ``slug/version``.

        A bare slug resolves to the project's latest version. Raises
        :class:`RecordNotFoundError` when no project matches, and
        :class:`AccessRestrictedError` when the project requires a signed Data
        Use Agreement — an access level no credentials object can satisfy.
        """
        slug, _, version = source_record_id.partition("/")
        match = self._find_project(slug, version or None)
        if match is None:
            raise RecordNotFoundError(
                f"{self.source_name} record {source_record_id!r} not found"
            )
        access_level = self._access_level(match)
        if access_level != "open":
            raise AccessRestrictedError(
                f"{self.source_name} record {source_record_id!r} has access "
                f"policy {match.get('access_policy')!r} and requires a signed "
                "Data Use Agreement"
            )
        return self._normalize_record(match)

    def _published_projects(self) -> List[dict[str, Any]]:
        """Fetch every published project."""
        response = self._request_with_rate_limit("GET", self._BASE_URL)
        projects: List[dict[str, Any]] = self._parse_json(response)
        return projects

    def _latest_versions_first(
        self, projects: List[dict[str, Any]]
    ) -> List[dict[str, Any]]:
        """Order current versions ahead of superseded ones, order stable."""
        return sorted(projects, key=lambda p: not p.get("is_latest_version"))

    def _find_project(
        self, slug: str, version: Optional[str]
    ) -> Optional[dict[str, Any]]:
        """Return the project for ``slug``, at ``version`` or the latest."""
        candidates = [p for p in self._published_projects() if p.get("slug") == slug]
        if not candidates:
            return None
        if version is not None:
            return next(
                (p for p in candidates if str(p.get("version")) == version), None
            )
        return next(
            (p for p in candidates if p.get("is_latest_version")), candidates[-1]
        )

    def _access_level(self, raw_record: dict[str, Any]) -> str:
        """Map a project's ``access_policy`` onto the normalized vocabulary."""
        policy = str(raw_record.get("access_policy", "")).lower()
        return _ACCESS_LEVELS.get(policy, "credentialed")

    def _normalize_record(
        self, raw_record: dict[str, Any]
    ) -> NormalizedDatasetRecord:
        """Map one PhysioNet project dict into a :class:`NormalizedDatasetRecord`.

        ``source_record_id`` is ``slug/version`` because PhysioNet publishes
        each version as its own record and a bare slug is therefore not
        unique. ``raw_metadata`` holds the untouched project dict and
        ``license_verified`` is always ``False``, even though ``license.name``
        looks structured — license verification is deferred to a downstream
        step, not decided at the connector layer. The list response carries no
        author field, so ``authors`` is always empty.
        """
        try:
            slug = raw_record["slug"]
            version = raw_record.get("version")
            license_info = raw_record.get("license") or {}
            return NormalizedDatasetRecord(
                source_name=self.source_name,
                source_record_id=f"{slug}/{version}" if version else slug,
                title=raw_record["title"],
                description=(
                    raw_record.get("short_description") or raw_record.get("abstract")
                ),
                authors=[],
                doi=raw_record.get("version_doi") or raw_record.get("core_doi"),
                license=license_info.get("name"),
                license_verified=False,
                url=(
                    f"https://physionet.org/content/{slug}/{version}/"
                    if version
                    else f"https://physionet.org/content/{slug}/"
                ),
                date_published=raw_record.get("publish_date"),
                subjects=list(raw_record.get("topics", [])),
                file_formats=[],
                raw_metadata=raw_record,
                access_level=self._access_level(raw_record),
            )
        except (KeyError, TypeError) as exc:
            raise NormalizationError(
                f"{self.source_name}: could not normalize record: {exc}"
            ) from exc
