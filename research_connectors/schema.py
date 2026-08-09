"""The single normalized record shape returned by every connector."""

from dataclasses import dataclass, field
from typing import Any, List, Optional


@dataclass(frozen=True, kw_only=True)
class NormalizedDatasetRecord:
    """A source-agnostic dataset record shared by all connectors.

    Every connector normalizes its source's response into this shape so
    downstream search, dedup, and licensing logic can operate without knowing
    which source a record came from.

    ``raw_metadata`` always holds the untouched source response for the record,
    populated by the connector that produced it, so nothing is lost during
    normalization and later steps (e.g. licensing verification) can fall back
    to it. ``license_verified`` stays ``False`` until a downstream licensing
    check confirms the license.

    ``access_level`` is one of ``"open"`` | ``"registration_required"`` |
    ``"credentialed"``, set per-record by the connector from source metadata.
    It is not a computed property and does not read the connector's own auth
    state (e.g. whether ``credentials`` were supplied).

    The dataclass is keyword-only so the field order above can match the spec
    even though defaulted and required fields are interleaved.
    """

    source_name: str
    source_record_id: str
    title: str
    description: Optional[str]
    authors: List[str] = field(default_factory=list)
    doi: Optional[str]
    license: Optional[str]
    license_verified: bool = False
    url: str
    date_published: Optional[str]
    subjects: List[str] = field(default_factory=list)
    file_formats: List[str] = field(default_factory=list)
    raw_metadata: dict[str, Any]
    access_level: str = "open"
    spatial_coverage: Optional[str] = None
    temporal_coverage: Optional[str] = None
    publishing_agency: Optional[str] = None
