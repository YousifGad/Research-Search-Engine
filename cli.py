"""Simple command-line interface for research_connectors.

Two ways to use it:

  One-shot commands:
    uv run cli.py search "student athlete academic performance"
    uv run cli.py search "covid" --source zenodo --max 10
    uv run cli.py get zenodo 1234
    uv run cli.py sources

  Interactive mode (no arguments):
    uv run cli.py
    > search student athlete academic performance
    > sources
    > detail 3          (show full detail for result #3 from the last search)
    > get zenodo 1234
    > help
    > quit
"""

from __future__ import annotations

import argparse
import shlex
import sys
import textwrap
from typing import List, Optional

from research_connectors import (
    AggregatedSearch,
    ConnectorError,
    DatasetAggregator,
    DEFAULT_CONNECTOR_CLASSES,
    NormalizedDatasetRecord,
)

DEFAULT_MAX_RESULTS = 10


# --------------------------------------------------------------------------
# Formatting helpers
# --------------------------------------------------------------------------

def source_names() -> List[str]:
    return [cls.source_name for cls in DEFAULT_CONNECTOR_CLASSES]


def wrap(text: Optional[str], width: int = 100, indent: str = "      ") -> str:
    if not text:
        return f"{indent}(no description)"
    text = " ".join(text.split())
    return textwrap.fill(text, width=width, initial_indent=indent, subsequent_indent=indent)


def print_record_line(position: int, record: NormalizedDatasetRecord) -> None:
    title = record.title[:78] + ("…" if len(record.title) > 78 else "")
    print(f"  {position:>2}. [{record.source_name:<10}] {title}")


def print_record_detail(record: NormalizedDatasetRecord) -> None:
    print(f"\n{record.title}")
    print(f"  source:       {record.source_name}  (id: {record.source_record_id})")
    print(f"  url:          {record.url}")
    print(f"  license:      {record.license or '—'} (verified={record.license_verified})")
    print(f"  access_level: {record.access_level}")
    if record.doi:
        print(f"  doi:          {record.doi}")
    if record.authors:
        print(f"  authors:      {', '.join(record.authors[:8])}")
    if record.date_published:
        print(f"  published:    {record.date_published}")
    if record.subjects:
        print(f"  subjects:     {', '.join(record.subjects[:8])}")
    if record.file_formats:
        print(f"  formats:      {', '.join(record.file_formats)}")
    print("  description:")
    print(wrap(record.description))


def print_diagnostics(search: AggregatedSearch) -> None:
    print(f"\n{search.summary()}")
    for source_name, outcome in search.by_source.items():
        print(f"  [{source_name:<10}] {outcome.explain()}")


# --------------------------------------------------------------------------
# Core actions (shared by one-shot and interactive modes)
# --------------------------------------------------------------------------

def do_search(
    aggregator: DatasetAggregator,
    query: str,
    max_results: int,
    source: Optional[str] = None,
) -> Optional[AggregatedSearch]:
    if not query:
        print("error: search needs a query, e.g. `search climate rainfall`")
        return None

    if source:
        try:
            connector = aggregator.connector_for(source)
        except KeyError:
            print(f"error: unknown source {source!r}. Try `sources` to list them.")
            return None
        try:
            result = connector.search_with_diagnostics(query, max_results)
        except ConnectorError as exc:
            print(f"error: {source} failed: {exc}")
            return None
        print(f"\nquery: {query!r}  source: {source}")
        print(f"why: {result.diagnostics.explain() if result.diagnostics else 'n/a'}")
        if not result.records:
            print("  (no results)")
        for i, record in enumerate(result.records, start=1):
            print_record_line(i, record)
        return AggregatedSearch(
            query=query,
            records=result.records,
            by_source={source: type("O", (), {
                "records": result.records,
                "explain": lambda self=None, r=result: (
                    r.diagnostics.explain() if r.diagnostics else "n/a"
                ),
            })()},
        )

    search = aggregator.search(query, max_results=max_results)
    print(f"\nquery: {query!r}")
    print(search.summary())
    if not search.records:
        print("  (no results across any source)")
    for i, record in enumerate(search.records, start=1):
        print_record_line(i, record)
    return search


def do_get(aggregator: DatasetAggregator, source: str, record_id: str) -> None:
    try:
        record = aggregator.get_dataset_by_id(source, record_id)
    except KeyError:
        print(f"error: unknown source {source!r}. Try `sources` to list them.")
        return
    except ConnectorError as exc:
        print(f"error: {type(exc).__name__}: {exc}")
        return
    print_record_detail(record)


def do_sources() -> None:
    print("Configured sources:")
    for name in source_names():
        print(f"  - {name}")


# --------------------------------------------------------------------------
# Interactive REPL
# --------------------------------------------------------------------------

HELP_TEXT = """\
Commands:
  search <query> [--source NAME] [--max N]   search one/all sources
  detail <N>                                  full detail for result #N of the last search
  get <source> <id>                           fetch one record directly by source + id
  diagnostics                                 show why each source returned what it did
  sources                                     list configured sources
  help                                        show this message
  quit / exit                                 leave
"""


def run_repl() -> None:
    aggregator = DatasetAggregator()
    last_search: Optional[AggregatedSearch] = None

    print("research_connectors — interactive mode. Type `help` for commands, `quit` to leave.")
    while True:
        try:
            line = input("\n> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not line:
            continue

        try:
            parts = shlex.split(line)
        except ValueError as exc:
            print(f"error: {exc}")
            continue

        cmd, args = parts[0].lower(), parts[1:]

        if cmd in ("quit", "exit"):
            break

        elif cmd == "help":
            print(HELP_TEXT)

        elif cmd == "sources":
            do_sources()

        elif cmd == "search":
            max_results = DEFAULT_MAX_RESULTS
            source = None
            query_tokens = []
            i = 0
            while i < len(args):
                if args[i] == "--source" and i + 1 < len(args):
                    source = args[i + 1]
                    i += 2
                elif args[i] == "--max" and i + 1 < len(args):
                    try:
                        max_results = int(args[i + 1])
                    except ValueError:
                        print("error: --max expects a number")
                    i += 2
                else:
                    query_tokens.append(args[i])
                    i += 1
            query = " ".join(query_tokens)
            last_search = do_search(aggregator, query, max_results, source)

        elif cmd == "detail":
            if not last_search or not last_search.records:
                print("error: no search results yet — run `search <query>` first")
                continue
            if not args:
                print("error: usage: detail <N>")
                continue
            try:
                idx = int(args[0])
            except ValueError:
                print("error: N must be a number")
                continue
            if not (1 <= idx <= len(last_search.records)):
                print(f"error: N must be between 1 and {len(last_search.records)}")
                continue
            print_record_detail(last_search.records[idx - 1])

        elif cmd == "get":
            if len(args) < 2:
                print("error: usage: get <source> <id>")
                continue
            do_get(aggregator, args[0], " ".join(args[1:]))

        elif cmd == "diagnostics":
            if not last_search:
                print("error: no search yet — run `search <query>` first")
                continue
            print_diagnostics(last_search)

        else:
            print(f"unknown command {cmd!r} — type `help` for the list")


# --------------------------------------------------------------------------
# One-shot argparse mode
# --------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cli.py",
        description="Search ten public research-dataset repositories through one interface.",
    )
    sub = parser.add_subparsers(dest="command")

    p_search = sub.add_parser("search", help="search one or all sources")
    p_search.add_argument("query", nargs="+", help="free-text query")
    p_search.add_argument("--source", help="limit to one source (see `sources`)")
    p_search.add_argument("--max", type=int, default=DEFAULT_MAX_RESULTS, dest="max_results")

    p_get = sub.add_parser("get", help="fetch one record by source + id")
    p_get.add_argument("source")
    p_get.add_argument("record_id")

    sub.add_parser("sources", help="list configured sources")

    return parser


def main() -> None:
    if len(sys.argv) == 1:
        run_repl()
        return

    parser = build_parser()
    args = parser.parse_args()

    if args.command == "sources" or args.command is None:
        do_sources()
        return

    aggregator = DatasetAggregator()

    if args.command == "search":
        do_search(aggregator, " ".join(args.query), args.max_results, args.source)
    elif args.command == "get":
        do_get(aggregator, args.source, args.record_id)


if __name__ == "__main__":
    main()
