"""Client-side query matching for sources with no free-text search.

Several sources (World Bank, Eurostat, PhysioNet, OpenML) publish a catalogue
but expose no usable search over it, so the connector fetches a window of that
catalogue and matches locally. Matching the query as one literal substring
fails on any multi-word query — no title contains the whole phrase — so the
query is tokenized and candidates are scored on the fraction of terms they
carry, then ranked best-first.

This module holds no HTTP logic; connectors call it after fetching.
"""

import re
from dataclasses import dataclass
from typing import Any, Callable, List, Sequence

#: Fraction of query terms a candidate must carry to count as a match. Half
#: keeps multi-word queries productive without admitting candidates that share
#: only one incidental term.
DEFAULT_MIN_SCORE = 0.5

#: Terms with no discriminating power in a dataset catalogue. Dropped from the
#: query, unless dropping them would leave nothing to match on.
_STOPWORDS = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "in",
        "is", "of", "on", "or", "that", "the", "to", "with",
        "data", "dataset", "datasets", "database",
    }
)

#: Terms this short must match a whole token; longer terms may match inside
#: one, so "student" still finds "students" without "ai" finding "said".
_SUBSTRING_MIN_LENGTH = 4

_TOKEN_RE = re.compile(r"[a-z0-9]+")


@dataclass(frozen=True)
class ClientSideSearch:
    """The outcome of matching a query against a locally-held corpus.

    ``matches`` counts every candidate at or above the threshold before
    ``ranked`` was truncated to ``max_results``; ``partial_matches`` counts
    those that carried at least one term but stayed below it. Together they
    say whether an empty ``ranked`` means "nothing resembles this query" or
    "the threshold was too strict".
    """

    ranked: List[dict[str, Any]]
    scanned: int
    matches: int
    partial_matches: int
    terms: List[str]


def tokenize(text: str) -> List[str]:
    """Split ``text`` into lowercase alphanumeric tokens."""
    return _TOKEN_RE.findall(text.lower())


def query_terms(query: str) -> List[str]:
    """Reduce ``query`` to its distinct, meaningful search terms.

    Stopwords are dropped, but a query made entirely of them keeps its tokens
    rather than becoming unmatchable.
    """
    tokens = tokenize(query)
    meaningful = [token for token in tokens if token not in _STOPWORDS]
    kept = meaningful or tokens
    return list(dict.fromkeys(kept))


def match_score(text: str, terms: Sequence[str]) -> float:
    """Return the fraction of ``terms`` present in ``text``, from 0.0 to 1.0."""
    if not terms:
        return 0.0
    tokens = tokenize(text)
    token_set = set(tokens)
    blob = " ".join(tokens)
    hits = sum(
        1
        for term in terms
        if (term in blob if len(term) >= _SUBSTRING_MIN_LENGTH else term in token_set)
    )
    return hits / len(terms)


def search_candidates(
    candidates: Sequence[dict[str, Any]],
    query: str,
    searchable_text: Callable[[dict[str, Any]], str],
    *,
    max_results: int,
    min_score: float = DEFAULT_MIN_SCORE,
) -> ClientSideSearch:
    """Rank ``candidates`` against ``query``, best match first.

    ``searchable_text`` extracts the text to match one candidate on — usually
    its title plus description and keywords. Candidates scoring at or above
    ``min_score`` are returned in descending score order (ties keep source
    order), truncated to ``max_results``.
    """
    terms = query_terms(query)
    scored = [
        (match_score(searchable_text(candidate), terms), index, candidate)
        for index, candidate in enumerate(candidates)
    ]
    matched = [entry for entry in scored if entry[0] >= min_score and entry[0] > 0]
    partial = sum(1 for score, _, _ in scored if 0 < score < min_score)
    matched.sort(key=lambda entry: (-entry[0], entry[1]))
    return ClientSideSearch(
        ranked=[candidate for _, _, candidate in matched[:max_results]],
        scanned=len(candidates),
        matches=len(matched),
        partial_matches=partial,
        terms=terms,
    )


def joined_text(*parts: Any) -> str:
    """Join heterogeneous metadata fields into one searchable string.

    Accepts strings, ``None``, and lists of strings so callers can pass a
    record's title, description, and keyword list directly.
    """
    chunks: List[str] = []
    for part in parts:
        if part is None:
            continue
        if isinstance(part, (list, tuple)):
            chunks.extend(str(item) for item in part if item is not None)
        else:
            chunks.append(str(part))
    return " ".join(chunks)
