"""Manual exploration script — hits real APIs to see connectors in action.

Not a test (tests use offline fixtures and were removed from this repo).
Run with: uv run main.py [query]

One query goes to :class:`DatasetAggregator`, which fans it out to every
connector. Each source reports why it returned what it did, so an empty result
is never ambiguous: the source found nothing, the source rejected the query's
shape, the client-side filter matched nothing, or the client-side filter never
scanned far enough.
"""

import sys

from research_connectors import (
    AggregatedSearch,
    DatasetAggregator,
    NormalizedDatasetRecord,
)

DEFAULT_QUERY = "student athlete academic performance"
MAX_RESULTS_PER_SOURCE = 3


def show(record: NormalizedDatasetRecord, indent: str = "  ") -> None:
    print(f"{indent}[{record.source_name}] {record.title!r}")
    print(f"{indent}  id: {record.source_record_id}")
    print(f"{indent}  url: {record.url}")
    print(f"{indent}  license: {record.license} (verified={record.license_verified})")
    print(f"{indent}  access_level: {record.access_level}")


def report_by_source(search: AggregatedSearch) -> None:
    """Print each source's own results and the reason behind them."""
    for source_name, outcome in search.by_source.items():
        print(f"\n=== {source_name} ===")
        print(f"  why: {outcome.explain()}")
        for record in outcome.records:
            show(record)


def report_merged(search: AggregatedSearch, limit: int = 10) -> None:
    """Print the interleaved cross-source list."""
    print(f"\n=== merged (top {limit}) ===")
    for position, record in enumerate(search.records[:limit], start=1):
        print(f"  {position}. [{record.source_name}] {record.title[:70]!r}")


def main() -> None:
    query = " ".join(sys.argv[1:]) or DEFAULT_QUERY
    aggregator = DatasetAggregator()

    print(f"query: {query!r}")
    search = aggregator.search(query, max_results=MAX_RESULTS_PER_SOURCE)
    print(f"result: {search.summary()}")

    report_by_source(search)
    report_merged(search)

    if not search.records:
        return

    # Records carry their own source, so a detail lookup routes back through
    # the aggregator without holding on to the connector that produced them.
    top = search.records[0]
    print(f"\n=== get_dataset_by_id({top.source_name!r}, {top.source_record_id!r}) ===")
    try:
        show(aggregator.get_dataset_by_id(top.source_name, top.source_record_id))
    except Exception as exc:  # broad: exploration script, connectors may have bugs
        print(f"  request failed: {exc!r}")


if __name__ == "__main__":
    main()
