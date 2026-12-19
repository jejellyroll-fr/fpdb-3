"""Qt-free search over the bundled guides (#1133).

The reader's search has two faces: find within the active guide, and a global
search across the bundled guides. Both lean on the same text folding, computed
here without Qt so it is testable headless and the reader only renders results.

Folding lowercases, strips accents and turns any run of non-alphanumerics into a
single space, so ``Déjà-vu!`` and ``deja vu`` normalize alike. Each emitted
character remembers the original index it came from, so a match in the folded
text maps back to the source for highlighting and excerpts. Only the bundled
guides are indexed -- never player histories, and nothing touches a database.

When a separate offline FTS index would be justified: the in-memory
:class:`SearchIndex` scores every section on every query, which stays instant
for the shipped corpus (the latency test on the shipped set pins it) but grows
linearly with the number of sections. A dedicated FTS index (SQLite FTS5 or
equivalent) becomes worth it when the corpus reaches thousands of sections,
when queries need phrase or proximity ranking rather than term presence, or
when p99 query latency measured on the shipped set approaches interactive
thresholds. Until then the in-memory index keeps the Help Center fully offline
with no extra artifact to bundle; adding FTS later is optional and must not
change the reader's offline guarantee.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from fpdb_3_legacy import help_index, help_topics

#: How much original text an excerpt keeps on each side of the match.
EXCERPT_RADIUS: Final = 70


def _fold_with_map(text: str) -> tuple[str, list[int]]:
    """Fold *text* and return it with a map from each folded index to the source.

    Case and accents are folded and every run of non-alphanumerics collapses to
    one space, so matching ignores case, accents and punctuation. Leading and
    trailing separators emit nothing, so the result needs no stripping.
    Standalone combining marks -- decomposed accents -- are skipped rather than
    treated as separators, so decomposed text folds like its precomposed
    equivalent and the source-offset map stays aligned.
    """
    chars: list[str] = []
    index_map: list[int] = []
    pending_separator = False
    for index, char in enumerate(text):
        if unicodedata.category(char) == "Mn":
            # A standalone combining mark strips to nothing under the accent
            # folding below; skipping it must not mark a word separator, or a
            # decomposed accent would split the word it belongs to.
            continue
        decomposed = unicodedata.normalize("NFD", char)
        folded = "".join(c for c in decomposed if unicodedata.category(c) != "Mn").casefold()
        word_chars = [c for c in folded if c.isalnum()]
        if word_chars:
            if pending_separator and chars:
                chars.append(" ")
                index_map.append(index)
            for word_char in word_chars:
                chars.append(word_char)
                index_map.append(index)
            pending_separator = False
        else:
            pending_separator = True
    return "".join(chars), index_map


def normalize(text: str) -> str:
    """The folded form of *text* used for matching queries and documents."""
    return _fold_with_map(text)[0]


def find_matches(text: str, query: str) -> list[tuple[int, int]]:
    """Every source-text span where *query* matches, in document order.

    Matching is done on the folded text and mapped back to source offsets, so
    case, accent and punctuation differences still highlight the right words.
    Spans are non-overlapping; an empty query matches nothing.
    """
    folded_text, index_map = _fold_with_map(text)
    folded_query = normalize(query)
    if not folded_query:
        return []
    spans: list[tuple[int, int]] = []
    start = 0
    while True:
        position = folded_text.find(folded_query, start)
        if position == -1:
            return spans
        end = position + len(folded_query)
        spans.append((index_map[position], index_map[end - 1] + 1))
        start = end


@dataclass(frozen=True)
class SearchDocument:
    """One indexed section: where it lives and the text it carries."""

    doc_id: str
    guide_title: str
    section_anchor: str
    section_title: str
    body: str


@dataclass(frozen=True)
class SearchResult:
    """One match: where to jump and a short excerpt showing why it matched."""

    doc_id: str
    guide_title: str
    section_anchor: str
    section_title: str
    excerpt: str
    score: int


def make_excerpt(body: str, terms: list[str], radius: int = EXCERPT_RADIUS) -> str:
    """A short window of *body* around the first term match, with ellipses."""
    folded_body, index_map = _fold_with_map(body)
    position = -1
    for term in terms:
        found = folded_body.find(term)
        if found != -1 and (position == -1 or found < position):
            position = found
    if position == -1:
        window = body[: 2 * radius].strip()
        return window + ("…" if len(body) > 2 * radius else "")
    match_start = index_map[position]
    start = max(0, match_start - radius // 2)
    end = min(len(body), match_start + radius)
    excerpt = body[start:end].strip()
    return ("…" if start > 0 else "") + excerpt + ("…" if end < len(body) else "")


class SearchIndex:
    """An in-memory index over the bundled guides' sections (#1133).

    Built once from the shipped documents and queried in memory; nothing is
    fetched and no database is touched. A document matches when every query term
    appears in its section title or body; title hits outrank body hits, and ties
    keep the order the documents were indexed in.
    """

    def __init__(self, documents: Iterable[SearchDocument]) -> None:
        self._entries: list[tuple[SearchDocument, str, str]] = [
            (document, normalize(document.section_title), normalize(document.body)) for document in documents
        ]

    def __len__(self) -> int:
        return len(self._entries)

    def search(self, query: str, limit: int = 20) -> list[SearchResult]:
        """Ranked matches for *query*; an empty or blank query matches nothing."""
        terms = normalize(query).split()
        if not terms:
            return []
        scored: list[tuple[int, int, SearchDocument]] = []
        for order, (document, folded_title, folded_body) in enumerate(self._entries):
            score = 0
            for term in terms:
                if term in folded_title:
                    score += 3
                elif term in folded_body:
                    score += 1
                else:
                    break  # a missing term disqualifies the document
            else:
                scored.append((score, order, document))
        scored.sort(key=lambda entry: (-entry[0], entry[1]))
        results: list[SearchResult] = []
        for score, _order, document in scored[:limit]:
            results.append(
                SearchResult(
                    doc_id=document.doc_id,
                    guide_title=document.guide_title,
                    section_anchor=document.section_anchor,
                    section_title=document.section_title,
                    excerpt=make_excerpt(document.body, terms),
                    score=score,
                )
            )
        return results


def corpus_documents(docs_dir: Path, carried: Callable[[Path], bool] | None = None) -> list[SearchDocument]:
    """One searchable document per section of every carried landing guide (#1133).

    *carried* is the bundle verdict -- ``BundleResolver.carries`` when the
    reader is wired to a resolver, so a packaged build indexes exactly what its
    manifest carries with intact bytes; without it, file existence in
    *docs_dir* decides, as the reader always has. Each document's ``doc_id`` is
    the guide's registry filename, so a result maps back to its file, and its
    ``section_anchor`` is the heading anchor the reader scrolls to.
    """
    documents: list[SearchDocument] = []
    for topic in help_topics.help_topics():
        path = docs_dir / topic.filename
        if carried is not None:
            if not carried(path):
                continue
        elif not path.is_file():
            continue
        for section, body in help_index.section_bodies(path):
            documents.append(
                SearchDocument(
                    doc_id=topic.filename,
                    guide_title=topic.title,
                    section_anchor=section.anchor,
                    section_title=section.title,
                    body=body,
                )
            )
    return documents


__all__ = [
    "EXCERPT_RADIUS",
    "SearchDocument",
    "SearchIndex",
    "SearchResult",
    "corpus_documents",
    "find_matches",
    "make_excerpt",
    "normalize",
]
