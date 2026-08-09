"""Tests for the NormalizedDatasetRecord schema."""

from research_connectors.schema import NormalizedDatasetRecord


def _minimal_record() -> NormalizedDatasetRecord:
    """Build a record passing only the fields that have no default."""
    return NormalizedDatasetRecord(
        source_name="zenodo",
        source_record_id="123",
        title="Example dataset",
        description=None,
        doi=None,
        license=None,
        url="https://example.org/records/123",
        date_published=None,
        raw_metadata={"id": "123"},
    )


def test_record_constructs_with_only_required_fields() -> None:
    record = _minimal_record()

    assert record.source_name == "zenodo"
    assert record.source_record_id == "123"
    assert record.title == "Example dataset"
    assert record.description is None
    assert record.doi is None
    assert record.license is None
    assert record.url == "https://example.org/records/123"
    assert record.date_published is None
    assert record.raw_metadata == {"id": "123"}

    # Defaulted fields.
    assert record.license_verified is False
    assert record.authors == []
    assert record.subjects == []
    assert record.file_formats == []


def test_list_fields_default_to_independent_empty_lists() -> None:
    first = _minimal_record()
    second = _minimal_record()

    for attr in ("authors", "subjects", "file_formats"):
        assert getattr(first, attr) == []
        assert getattr(second, attr) == []
        # Each instance gets its own list, not a shared class-level default.
        assert getattr(first, attr) is not getattr(second, attr)


def test_phase2_fields_default_when_unset() -> None:
    record = _minimal_record()

    assert record.access_level == "open"
    assert record.spatial_coverage is None
    assert record.temporal_coverage is None
    assert record.publishing_agency is None
