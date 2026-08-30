# research_connectors

Ten public dataset repositories behind one interface. Every connector answers the
same two questions — *search this source* and *fetch this record* — and returns
the same normalized record shape, so downstream code never needs to know which
source a dataset came from.

This document describes what the code does. It is a breakdown of the
architecture and of each source's real behavior, not a usage guide.

---

## The shape of the package

```
research_connectors/
├── schema.py                    the one record type every connector returns
├── exceptions.py                the one error hierarchy every connector raises
├── base.py                      HTTP mechanics: retries, backoff, diagnostics
├── rate_limiter.py              token bucket, per-source budgets
├── credentials.py               optional injected auth material
├── query.py                     client-side matching for sources with no search
├── diagnostics.py               why a search returned what it returned
├── aggregator.py                one query fanned out across every connector
├── ckan_portal_connector.py     shared base for CKAN-backed portals
├── socrata_portal_connector.py  shared base for Socrata-backed portals
└── connectors/                  the ten sources
```

Layers depend downward only. A connector knows its source's API and nothing
about transport; `base.py` knows transport and nothing about any source.

---

## Core design constraints

Three rules hold across the whole package, and a violation is a defect even if
the code works:

**HTTP mechanics live only in `base.py` and `rate_limiter.py`.** Every outbound
request goes through `BaseDatasetConnector._request_with_rate_limit`, which
acquires a rate-limiter token, retries 5xx / 429 / timeouts with exponential
backoff, and never retries other 4xx responses. A connector that implements its
own throttling or retry loop is a defect. A connector's job is building one
request and mapping one response.

**`raw_metadata` always holds the untouched source payload.** Normalization is
lossy by design; the original is kept alongside so downstream steps can recover
anything the normalized shape dropped.

**`license_verified` is always `False`.** Several sources return structured
license metadata and connectors pass it through into `license`, but verifying
it is a downstream concern. No connector decides that a license is trustworthy.

---

## The normalized record

`NormalizedDatasetRecord` ([schema.py](research_connectors/schema.py)) is a
frozen, keyword-only dataclass. Required on every record: `source_name`,
`source_record_id`, `title`, `description`, `doi`, `license`, `url`,
`date_published`, `raw_metadata`. List fields (`authors`, `subjects`,
`file_formats`) default to empty rather than `None`.

`access_level` is one of `"open"`, `"registration_required"`, or
`"credentialed"`, set per record from the source's own metadata. It describes
the *record*, not the connector's auth state — a credentialed record reports
`"credentialed"` whether or not credentials were supplied.

Optional enrichment fields — `spatial_coverage`, `temporal_coverage`,
`publishing_agency` — are populated by the sources that carry them.

---

## Transport: `base.py`

`BaseDatasetConnector` is the abstract base. Subclasses set `source_name` and
implement `search_datasets`, `get_dataset_by_id`, and `_normalize_record`.

What the base provides:

- **`_request_with_rate_limit`** — the single outbound path. Acquires a token,
  makes the request, and classifies the response. Retries are exhausted into
  `RateLimitExceededError` for a run of 429s and `APIRequestError` otherwise.
- **A `User-Agent` on every request.** Not cosmetic: Harvard Dataverse's native
  API answers the default `python-requests/x.y` agent with a 403 while letting
  its search API through. Identifying the client is a transport concern, so it
  is set once here rather than per connector.
- **`_parse_json`** — translates a 2xx response carrying a non-JSON body (an
  anti-bot challenge page, typically) into `APIRequestError` rather than
  letting a `ValueError` escape.
- **`search_with_diagnostics`** and **`_note_search`** — the diagnostics
  plumbing described below.

`RateLimiter` ([rate_limiter.py](research_connectors/rate_limiter.py)) is a
token bucket with a per-source budget (20–60 requests/minute depending on the
source, 30 as the fallback for unknown sources). It blocks rather than
rejecting. `time_func` and `sleep_func` are injectable so a fake clock can
drive it without waiting.

`SourceCredentials` ([credentials.py](research_connectors/credentials.py))
carries an optional `token` and Socrata `app_token`. Credentials are always
passed in by the caller, never read from committed config.

---

## Errors

All errors descend from `ConnectorError`, so a caller can handle any connector
failure without knowing the source. Source-specific error types never escape.

| Exception | Meaning |
|---|---|
| `APIRequestError` | An HTTP request failed. Carries `source_name`, `status_code`, `endpoint`. |
| `RateLimitExceededError` | Rate limited and retries exhausted. |
| `RecordNotFoundError` | The requested record does not exist at the source. |
| `NormalizationError` | A response could not be mapped into the record schema. |
| `AuthenticationRequiredError` | Credentials are needed and were not supplied, or were rejected. |
| `AccessRestrictedError` | Credentials are valid but insufficient for one record — e.g. a dataset behind a signed Data Use Agreement. Not fixable with a different token. |

---

## Two ways a source gets searched

Sources fall into two groups, and the difference drives much of the code.

**Server-side search** — Zenodo, Harvard Dataverse, data.gov, CDC, re3data,
NASA CMR. The source runs the query. The connector passes the query through and
maps the response. What differs between them is *semantics*: some OR the query
terms and rank by relevance (Zenodo, Dataverse, CKAN, Socrata), others AND every
term (re3data, NASA CMR, data.gov). ORing means a long query widens the result
set and admits weak matches; ANDing means a long query narrows to nothing. Each
connector records which behavior its source has.

**Client-side search** — World Bank, Eurostat, PhysioNet, OpenML. These publish
a catalogue but expose no usable free-text search, so the connector fetches a
window of the catalogue and matches locally using
[query.py](research_connectors/query.py):

1. The query is tokenized and stopwords are dropped (unless that would leave
   nothing to match on).
2. Each candidate is scored on the *fraction of query terms it carries*, over
   its title plus description and keywords. Terms of four characters or more
   may match inside a token, so `student` finds `students`; shorter terms must
   match a whole token, so `ai` does not find `said`.
3. Candidates at or above `DEFAULT_MIN_SCORE` (half the terms) are ranked
   best-first and truncated to `max_results`.

Matching the query as one literal substring — which is what a naive
implementation does — fails on every multi-word query, because no title
contains the whole phrase.

The **scan window** is deliberately independent of `max_results`. How many
records a caller wants must not determine how much of the catalogue is
searched. World Bank fetches 20,000 indicators per search against a catalogue
of roughly 29,500; OpenML fetches 10,000 against roughly 6,400, covering it
entirely. When the window does not cover the corpus, that fact is reported
rather than hidden.

---

## Search diagnostics

An empty result list is ambiguous on its own. `SearchDiagnostics`
([diagnostics.py](research_connectors/diagnostics.py)) names the cases apart:

| `SearchOutcome` | What actually happened |
|---|---|
| `RESULTS` | At least one record came back. |
| `SOURCE_RETURNED_EMPTY` | The source ran the search and found nothing. Typical for a long query against a source that ANDs terms. |
| `SOURCE_REPORTED_NO_MATCH` | The source signalled "no match" out of band instead of returning an empty list — OpenML answers an unmatched name with HTTP 412. Without this, a swallowed 412 is indistinguishable from a genuine empty response. |
| `FILTERED_OUT_LOCALLY` | The whole corpus was scanned client-side and nothing matched. Widening the window would not help; the query is the problem. |
| `SCAN_WINDOW_TOO_SMALL` | Nothing matched client-side, but only part of the corpus was scanned. A match may exist beyond the window. |

The last two are distinct precisely because the fix is different.

Alongside the outcome, the record carries `candidates_scanned`, `corpus_size`,
`matches_before_truncation`, and `partial_matches` (candidates that carried at
least one term but fell below the threshold — this separates "the corpus has
nothing like this" from "the threshold was too strict"). `scanned_whole_corpus`
answers whether the window was complete, or `None` when unknowable.
`explain()` renders one human-readable line.

Connectors end `search_datasets` with `return self._note_search(...)`, so
records and their explanation cannot drift apart. `search_with_diagnostics()`
returns both together as a `SearchResult`; plain `search_datasets()` still
returns just the records.

---

## The aggregator

`DatasetAggregator` ([aggregator.py](research_connectors/aggregator.py)) fans
one query out to every connector and collects the answers.

- **Per-source failure isolation.** A `ConnectorError` from one source is
  recorded in that source's `SourceOutcome`, not raised — one dead API costs
  you that source, not the other nine. Anything that is *not* a
  `ConnectorError` is a bug rather than a source failure, and propagates.
- **Diagnostics survive aggregation.** Each `SourceOutcome` holds either the
  source's `SearchDiagnostics` or the error it raised, never both.
- **Merging is interleaving, not reconciliation.** Records round-robin across
  sources so a single prolific source cannot own the head of the list. There is
  no cross-source relevance score to merge on, and no deduplication — that
  needs identity resolution this layer has no basis to perform.
- **Concurrent by default** (`max_workers=8`), one thread per source, since the
  work is almost entirely waiting on HTTP. Safe because each connector owns its
  own session and rate limiter. `max_workers=1` runs serially, which is also
  required if one `RateLimiter` instance is shared across connectors. Result
  ordering is identical either way.

`AggregatedSearch` exposes the merged `records`, the `by_source` outcomes, and
`succeeded` / `failed` / `sources_with_records` / `summary()`.
`get_dataset_by_id(source_name, id)` routes a detail lookup back to the right
connector, since every record carries the source that produced it.

---

## The ten sources

Two shared bases cover portal software rather than individual sites:
`CkanPortalConnector` (CKAN Action API) and `SocrataPortalConnector` (Socrata
Discovery API); a subclass sets only `source_name` and `portal_base_url`.

| Source | Unit returned | Search | Notable behavior |
|---|---|---|---|
| **Zenodo** | Datasets | Server, ORs terms | Matches across all metadata fields, so weak single-term matches rank in among 38k+ hits for a four-word query. |
| **Harvard Dataverse** | Datasets | Server, ORs terms | Search and native APIs return **completely different record shapes**; `_normalize_record` detects which and maps both. Only the native shape carries a license. Its WAF 403s the default requests user-agent. |
| **data.gov** | Datasets | Server, ANDs terms | CKAN Action API is retired — every `/api/3/action/*` route 404s. Targets the DCAT-US Catalog API instead, keyed by api.data.gov. Records resolve by **slug**, not CKAN package id. |
| **CDC** | Datasets | Server, ORs terms | Socrata Discovery API. An app token raises the rate limit substantially. |
| **PhysioNet** | Projects | Client-side | **No per-project endpoint exists**; both search and detail read the published-project list. Each *version* is a separate record, so ids are `slug/version`. Current versions rank above superseded ones. Non-open access policies raise `AccessRestrictedError` on detail lookup — a signed DUA is not something a token can satisfy. |
| **re3data** | **Repositories, not datasets** | Server, ANDs terms | Flagged with `raw_metadata['record_type'] == 'repository'`. XML; the search and single-repository endpoints use different tag vocabularies and namespacing, both handled. |
| **NASA Earthdata** | CMR collections | Server, ANDs keywords | Collections are the dataset-level unit; granules are out of scope. Search metadata is open, only file download needs Earthdata Login. |
| **OpenML** | Datasets | Client-side | Its only server-side filter, `data_name`, matches names **exactly** — `student` finds nothing though such datasets exist. Tried as a fast path, backed by a full catalogue scan. Only names are searchable in the list response. |
| **Eurostat** | SDMX dataflows | Client-side | Returns the entire catalogue with no search, so an empty result is never a scan-window problem. Namespaced SDMX 2.1 XML. |
| **World Bank** | Indicators | Client-side | No free-text search over ~29,500 indicators; the API caps a page at 20,000, so one page cannot cover the catalogue and the shortfall is reported. |

---

## Out of scope

Deliberately absent, and not to be added opportunistically: caching, database
writes, orchestration, cross-source deduplication, and pagination. License
*verification* is likewise downstream — connectors pass license strings through
untouched and never mark them verified.
