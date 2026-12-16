"""Manual review predicates in the analytics filter registry (#973, #979)."""

from __future__ import annotations

import pytest

from fpdb_3_legacy.analytics_query import FILTERS, Query, compile_filters, run_hand_ids, run_query
from fpdb_3_legacy.analytics_review_filters import (
    REVIEW_FILTERS,
    compile_review_filter,
    missing_tag_ids,
    tag_ids_for,
)
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.hand_bookmarks import REVIEW_REVIEWED, HandBookmarkRepository
from fpdb_3_legacy.Importer import Importer
from tests.helpers import analytics_golden as golden


@pytest.fixture
def db(tmp_path) -> Database:
    config = golden.build_config(tmp_path)
    database = Database(config)
    database.recreate_tables()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = database
    for path in golden.golden_files():
        importer.addImportFile(str(path), "PokerStars")
    importer.runImport()
    yield database
    database.close_connection()


def _hands(db: Database) -> list[int]:
    return sorted(set(run_hand_ids(db, Query(metric="opportunities"))))


def _opportunities(db: Database, **filters) -> int:
    return sum(r.opportunities for r in run_query(db, Query(metric="opportunities", filters=filters)).rows)


def test_the_review_filters_are_registered() -> None:
    assert set(REVIEW_FILTERS) <= set(FILTERS)
    assert FILTERS["favorite"].aliases == ("H", "G")


def test_favorites_select_exactly_the_marked_hands(db: Database) -> None:
    hands = _hands(db)
    assert len(hands) >= 3
    repo = HandBookmarkRepository(db)
    marked = hands[:2]
    for hand in marked:
        repo.mark(hand)

    chosen = sorted(set(run_hand_ids(db, Query(metric="opportunities", filters={"favorite": True}))))
    others = sorted(set(run_hand_ids(db, Query(metric="opportunities", filters={"favorite": False}))))
    total = _opportunities(db)

    assert chosen == marked
    assert others == [h for h in hands if h not in marked]
    # The two halves partition the population: no decision lost or counted twice.
    assert _opportunities(db, favorite=True) + _opportunities(db, favorite=False) == total


def test_no_bookmarks_is_an_empty_selection_not_everything(db: Database) -> None:
    assert _opportunities(db, favorite=True) == 0
    assert _opportunities(db, favorite=False) == _opportunities(db) > 0


def test_several_tags_never_inflate_counts(db: Database) -> None:
    hand = _hands(db)[0]
    repo = HandBookmarkRepository(db)
    repo.mark(hand)
    for name in ("bluff", "river", "hero call"):
        repo.assign_tag(hand, name)
    ids = tag_ids_for(repo, ["bluff", "river", "hero call"])

    plain = _opportunities(db, favorite=True)
    assert plain > 0
    assert _opportunities(db, hand_tag_any=ids) == plain
    assert _opportunities(db, hand_tag_all=ids) == plain


def test_any_and_all_have_their_own_meaning(db: Database) -> None:
    a, b = _hands(db)[:2]
    repo = HandBookmarkRepository(db)
    repo.mark(a)
    repo.mark(b)
    repo.assign_tag(a, "x")
    repo.assign_tag(a, "y")
    repo.assign_tag(b, "x")
    x, y = tag_ids_for(repo, ["x", "y"])

    def chosen(**f) -> list[int]:
        return sorted(set(run_hand_ids(db, Query(metric="opportunities", filters=f))))

    assert chosen(hand_tag_any=[x, y]) == [a, b]
    assert chosen(hand_tag_all=[x, y]) == [a]
    assert chosen(hand_tag_any=[y]) == [a]


def test_review_status_is_independent_of_tags(db: Database) -> None:
    a, b = _hands(db)[:2]
    repo = HandBookmarkRepository(db)
    repo.mark(a)
    repo.mark(b)
    repo.set_review_status(a, REVIEW_REVIEWED)

    def chosen(status) -> list[int]:
        return sorted(set(run_hand_ids(db, Query(metric="opportunities", filters={"review_status": status}))))

    assert chosen("reviewed") == [a]
    assert chosen("unreviewed") == [b]
    assert chosen(["reviewed", "unreviewed"]) == [a, b]
    assert sorted(set(run_hand_ids(db, Query(metric="opportunities", filters={"favorite": True})))) == [a, b]


def test_a_deleted_tag_is_reported_and_never_widens_the_result(db: Database) -> None:
    hand = _hands(db)[0]
    repo = HandBookmarkRepository(db)
    repo.mark(hand)
    repo.assign_tag(hand, "gone")
    (tag_id,) = tag_ids_for(repo, ["gone"])
    assert _opportunities(db, hand_tag_any=[tag_id]) > 0

    repo.delete_tag("gone")

    assert missing_tag_ids(repo, [tag_id]) == [tag_id]
    assert _opportunities(db, hand_tag_any=[tag_id]) == 0  # not "every hand"
    with pytest.raises(ValueError, match="No tag named"):
        tag_ids_for(repo, ["gone"])


def test_bad_values_are_refused() -> None:
    for name, value in (
        ("hand_tag_any", []),
        ("hand_tag_all", ["x"]),
        ("hand_tag_any", [0]),
        ("hand_tag_any", [True]),
        ("review_status", "done"),
        ("review_status", []),
    ):
        with pytest.raises(ValueError):
            compile_review_filter(name, value, "?")
    with pytest.raises(ValueError, match="Not a review filter"):
        compile_review_filter("tournament", True, "?")


@pytest.mark.parametrize(("backend", "placeholder"), [("sqlite", "?"), ("postgresql", "%s"), ("mysql", "%s")])
def test_values_are_bound_never_inlined(backend: str, placeholder: str) -> None:
    conditions, params, aliases = compile_filters(
        {"favorite": True, "review_status": ["reviewed"], "hand_tag_any": [41, 42], "hand_tag_all": [43]},
        placeholder,
        backend,
    )
    sql = " ".join(conditions)
    assert params == ["reviewed", 41, 42, 43]
    assert "41" not in sql and "reviewed" not in sql
    assert sql.count(placeholder) == 4
    assert {"H", "G"} <= aliases


def test_a_manual_selection_is_described_as_a_sample() -> None:
    from fpdb_3_legacy.research_browser import FILTER_SPECS
    from fpdb_3_legacy.research_labels import describe_query, review_selection_notice

    assert review_selection_notice({"street": "flop"}) == ""
    assert review_selection_notice({"hand_tag_any": []}) == ""
    assert "not a representative baseline" in review_selection_notice({"favorite": True})

    plain = describe_query({"metric": "opportunities", "filters": {"hero": True}}, FILTER_SPECS)
    chosen = describe_query({"metric": "opportunities", "filters": {"hero": True, "favorite": True}}, FILTER_SPECS)
    assert "sample you chose" not in plain
    assert "in hands you marked as favorites" in chosen and "sample you chose" in chosen
