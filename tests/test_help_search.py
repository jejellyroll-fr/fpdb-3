"""The Qt-free search folding, find-in-page and global index (#1133).

These cases build synthetic documents, so the assertions do not depend on a
guide's wording. They pin the acceptance points: case-insensitive queries,
accents, punctuation, empty results, next/previous matches, and ranked global
results with excerpts.
"""

from __future__ import annotations

import pytest

from fpdb_3_legacy import help_search
from fpdb_3_legacy.help_search import SearchDocument, SearchIndex

# --- normalize ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Filters", "filters"),
        ("Déjà vu!", "deja vu"),
        ("Référence", "reference"),
        ("cash-flow", "cash flow"),
        ("cash  flow", "cash flow"),
        ("  padded  ", "padded"),
        ("What is applied: the chips", "what is applied the chips"),
        ("l'été", "l ete"),
    ],
)
def test_normalize_folds_case_accents_and_punctuation(raw, expected) -> None:
    assert help_search.normalize(raw) == expected


def test_normalize_empty_and_blank() -> None:
    assert help_search.normalize("") == ""
    assert help_search.normalize("   ---  ") == ""


def test_normalize_ignores_standalone_combining_marks() -> None:
    """Decomposed accents fold exactly like their precomposed equivalents.

    A standalone combining mark strips to nothing under accent folding: it must
    be skipped without marking a word separator, so ``Re\\u0301fe\\u0301rence``
    folds to the same ``reference`` as the precomposed ``Référence`` (review
    thread on #1256).
    """
    decomposed = "Re\u0301fe\u0301rence"
    assert help_search.normalize(decomposed) == "reference"
    assert help_search.normalize(decomposed) == help_search.normalize("Référence")


def test_find_matches_maps_decomposed_accents_back_to_the_source() -> None:
    """A match on decomposed text spans the source word with its combining marks."""
    text = "La Re\u0301fe\u0301rence des filtres"
    spans = help_search.find_matches(text, "reference")
    assert len(spans) == 1
    start, end = spans[0]
    assert help_search.normalize(text[start:end]) == "reference"


# --- find_in_page (next/previous matches) ------------------------------------


def test_find_matches_is_case_and_accent_insensitive() -> None:
    assert help_search.find_matches("Déjà vu Déjà", "deja") == [(0, 4), (8, 12)]


def test_find_matches_handles_punctuation_and_maps_offsets() -> None:
    # 'Cash-flow' folds to 'cash flow'; the match maps back to the source span.
    assert help_search.find_matches("Cash-flow planning", "cash flow") == [(0, 9)]


def test_find_matches_returns_spans_in_order_for_next_previous() -> None:
    spans = help_search.find_matches("alpha beta alpha gamma alpha", "alpha")
    assert spans == [(0, 5), (11, 16), (23, 28)]
    # next/previous walk the ordered spans without leaving the list
    assert spans[0] < spans[1] < spans[2]


def test_find_matches_empty_query_and_no_match() -> None:
    assert help_search.find_matches("anything", "") == []
    assert help_search.find_matches("anything", "   ") == []
    assert help_search.find_matches("anything", "zzz") == []


def test_find_matches_spans_point_at_the_source_words() -> None:
    text = "Les filters et les Filters"
    for start, end in help_search.find_matches(text, "filters"):
        assert text[start:end].lower() == "filters"


# --- excerpts -----------------------------------------------------------------


def test_excerpt_centres_on_the_match_with_ellipses() -> None:
    body = "word " * 40 + "needles" + " word" * 40
    excerpt = help_search.make_excerpt(body, ["needles"], radius=20)
    assert "needles" in excerpt
    assert excerpt.startswith("…") and excerpt.endswith("…")


def test_excerpt_of_a_short_body_has_no_ellipses() -> None:
    assert help_search.make_excerpt("a short body with filters", ["filters"]) == "a short body with filters"


# --- global index -------------------------------------------------------------


def _doc(doc_id: str, title: str, body: str, anchor: str = "s") -> SearchDocument:
    return SearchDocument(
        doc_id=doc_id,
        guide_title=title,
        section_anchor=anchor,
        section_title=title,
        body=body,
    )


@pytest.fixture
def index() -> SearchIndex:
    return SearchIndex(
        [
            _doc("filters", "Filters", "Apply period and density filters to the table."),
            _doc("hud", "Dynamic HUD", "Panels show live stats during play."),
            _doc("ref", "Référence", "Le moteur de requête et ses filtres avancés."),
        ]
    )


def test_search_is_case_and_accent_insensitive(index) -> None:
    # case and accents fold, but folding does not translate between languages:
    # English "filters" does not match French "filtres".
    assert [r.doc_id for r in index.search("FILTERS")] == ["filters"]
    assert [r.doc_id for r in index.search("reference")] == ["ref"]
    assert [r.doc_id for r in index.search("référence")] == ["ref"]
    assert [r.doc_id for r in index.search("filtres")] == ["ref"]


def test_search_matches_punctuation_in_the_body(index) -> None:
    mixed = SearchIndex([_doc("d", "D", "cash-flow planning")])
    assert [r.doc_id for r in mixed.search("cash flow")] == ["d"]


def test_search_requires_every_term(index) -> None:
    assert index.search("filters hud") == []  # no single section carries both
    assert [r.doc_id for r in index.search("filters table")] == ["filters"]


def test_search_ranks_title_hits_above_body_hits() -> None:
    ranked = SearchIndex(
        [
            _doc("body", "Other", "the word filters appears in the body"),
            _doc("title", "Filters", "unrelated body"),
        ]
    )
    assert [r.doc_id for r in ranked.search("filters")] == ["title", "body"]
    assert ranked.search("filters")[0].score > ranked.search("filters")[1].score


def test_search_empty_query_and_no_match(index) -> None:
    assert index.search("") == []
    assert index.search("   ") == []
    assert index.search("nonexistentterm") == []


def test_search_respects_the_limit(index) -> None:
    many = SearchIndex([_doc(str(i), "Filters", "filters body") for i in range(30)])
    assert len(many.search("filters", limit=5)) == 5
    assert len(many.search("filters")) == 20  # default limit


def test_search_results_carry_anchor_guide_and_excerpt(index) -> None:
    (result,) = index.search("moteur")
    assert result.doc_id == "ref"
    assert result.guide_title == "Référence"
    assert result.section_anchor == "s"
    assert "moteur" in result.excerpt


def test_search_ties_keep_index_order() -> None:
    tied = SearchIndex([_doc("first", "Same", "body"), _doc("second", "Same", "body")])
    assert [r.doc_id for r in tied.search("same")] == ["first", "second"]


def test_index_len_and_blank_documents() -> None:
    empty = SearchIndex([])
    assert len(empty) == 0
    assert empty.search("anything") == []
