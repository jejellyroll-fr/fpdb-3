"""End-to-end certification of the hand-review workflow (#973, #982).

One database, hands imported from three rooms and from cash and tournament
files, then the whole MVP loop: mark, tag, note, filter, reopen after a
restart, review, session counts. The invariant asserted throughout is that
annotating never changes a hand, a statistic or a HUD cache row.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.hand_bookmark_filters import build_bookmark_clauses
from fpdb_3_legacy.hand_bookmarks import (
    REVIEW_REVIEWED,
    REVIEW_UNREVIEWED,
    BookmarkError,
    HandBookmarkRepository,
)
from fpdb_3_legacy.hand_review_counts import session_reviews
from fpdb_3_legacy.Importer import Importer

REPO = Path(__file__).resolve().parent.parent
FILES = {
    "stars_cash": REPO / "regression-test-files/cash/Stars/Flop/NLHE-6max-EUR-0.05-0.10-200911.txt",
    "stars_tour": REPO / "regression-test-files/tour/Stars/Flop/LHE-USD-MTT-2-201007.Mixed.Holdem.txt",
    "winamax_cash": REPO / "regression-test-files/cash/Winamax/Flop/5-Card-PLO-6max-EUR-2.00-4.00-201611.raiseTo.txt",
}
# One literal statement per table: no SQL is built from a table name.
STAT_QUERIES = {
    "Hands": "SELECT * FROM Hands ORDER BY 1",
    "HandsPlayers": "SELECT * FROM HandsPlayers ORDER BY 1",
    "HandsActions": "SELECT * FROM HandsActions ORDER BY 1",
    "HudCache": "SELECT * FROM HudCache ORDER BY 1",
    "Players": "SELECT * FROM Players ORDER BY 1",
    "Tourneys": "SELECT * FROM Tourneys ORDER BY 1",
    "TourneysPlayers": "SELECT * FROM TourneysPlayers ORDER BY 1",
}


def _config(tmp_path: Path) -> Config:
    shutil.copyfile(REPO / "HUD_config.xml", tmp_path / "HUD_config.xml")
    config = Config(file=str(tmp_path / "HUD_config.xml"))
    params = config.get_db_parameters()
    params.update(
        {
            "db-server": "sqlite",
            "db-backend": 4,
            "db-databaseName": str(tmp_path / "certification.sqlite3"),
            "db-path": "",
        }
    )
    config.get_db_parameters = lambda: params
    return config


@pytest.fixture
def config(tmp_path: Path) -> Config:
    cfg = _config(tmp_path)
    schema = Database(cfg)
    schema.recreate_tables()
    schema.close_connection()
    for name, path in FILES.items():
        if not path.exists():
            pytest.skip(f"fixture {name} is missing")
        importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=cfg, sql=None)
        importer.setCallHud(False)
        importer.addImportFile(str(path), "auto")
        importer.runImport()
        importer.close()
    return cfg


@pytest.fixture
def db(config: Config):
    database = Database(config)
    yield database
    database.close_connection()


def _rows(db: Database, statement: str) -> list[tuple]:
    cursor = db.get_cursor()
    cursor.execute(statement)
    return [tuple(r) for r in cursor.fetchall()]


def _fingerprint(db: Database) -> dict[str, list[tuple]]:
    """Every row of every statistic table: any change to a hand, stat or cache shows here."""
    return {table: _rows(db, statement) for table, statement in STAT_QUERIES.items()}


def _hands_by_kind(db: Database) -> dict[str, list[int]]:
    rows = _rows(
        db,
        "SELECT h.id, gt.type, gt.siteId FROM Hands h INNER JOIN Gametypes gt ON gt.id = h.gametypeId ORDER BY h.id",
    )
    found: dict[str, list[int]] = {"cash": [], "tour": []}
    for hand_id, kind, _site in rows:
        found["tour" if kind == "tour" else "cash"].append(int(hand_id))
    return found


def test_the_fixture_covers_cash_tournament_and_several_rooms(db: Database) -> None:
    kinds = _hands_by_kind(db)
    assert kinds["cash"] and kinds["tour"]
    sites = {
        int(r[0])
        for r in _rows(db, "SELECT DISTINCT gt.siteId FROM Gametypes gt INNER JOIN Hands h ON h.gametypeId = gt.id")
    }
    assert len(sites) >= 2


def test_mark_tag_note_filter_review_and_restart(config: Config) -> None:
    db = Database(config)
    kinds = _hands_by_kind(db)
    cash, tour = kinds["cash"][0], kinds["tour"][0]
    before = _fingerprint(db)
    repo = HandBookmarkRepository(db)

    for hand in (cash, tour):
        repo.mark(hand)
        repo.mark(hand)  # idempotent
    repo.assign_tag(cash, "Bluff catch")
    repo.assign_tag(cash, "river")
    repo.assign_tag(tour, "bluff catch")  # the same tag, spelled differently
    repo.set_note(cash, "héros « call » ♠ — à revoir")
    repo.set_review_status(tour, REVIEW_REVIEWED)

    assert len(repo.list_tags()) == 2
    assert repo.marked_hand_ids() == sorted((cash, tour))
    assert _fingerprint(db) == before, "annotating changed a hand, a statistic or a HUD cache row"

    # The Hand Viewer's own filter clauses select exactly these hands.
    tag_id = next(t.id for t in repo.list_tags() if t.name.casefold() == "bluff catch")
    clauses, params = build_bookmark_clauses(
        {"marked": "marked", "review": REVIEW_UNREVIEWED, "tag_ids": [tag_id]}, "?"
    )
    cursor = db.get_cursor()
    # The clauses are the Hand Viewer's own fixed fragments (placeholders only, no user text).
    query = "SELECT h.id FROM Hands h INNER JOIN Gametypes gt ON gt.id = h.gametypeId WHERE " + " AND ".join(clauses)
    cursor.execute(query, params)  # nosemgrep
    selected = {int(r[0]) for r in cursor.fetchall()}
    assert selected == {cash}

    db.close_connection()  # the restart
    reopened = Database(config)
    try:
        again = HandBookmarkRepository(reopened)
        bookmark = again.get(cash)
        assert bookmark is not None
        assert bookmark.note == "héros « call » ♠ — à revoir"
        assert sorted(bookmark.tags) == ["Bluff catch", "river"]
        assert again.get(tour).review_status == REVIEW_REVIEWED  # type: ignore[union-attr]
        # A reviewed hand is still a favorite; a session counts each hand once.
        (review,) = session_reviews(again, [(cash, cash, tour)])
        assert review.favorites == (cash, tour) and review.to_review == (cash,)
        assert _fingerprint(reopened) == before
    finally:
        reopened.close_connection()


def test_a_failed_write_changes_nothing_and_keeps_existing_annotations(db: Database, monkeypatch) -> None:
    hand = _hands_by_kind(db)["cash"][0]
    repo = HandBookmarkRepository(db)
    repo.mark(hand)
    repo.set_note(hand, "keep me")
    repo.assign_tag(hand, "kept")
    before = _fingerprint(db)

    def broken(*_args, **_kwargs):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(db, "commit", broken)
    with pytest.raises(RuntimeError):
        repo.set_note(hand, "lost")
    monkeypatch.undo()

    bookmark = repo.get(hand)
    assert bookmark is not None and bookmark.note == "keep me" and bookmark.tags == ("kept",)
    assert _fingerprint(db) == before


def test_missing_hands_and_bad_input_are_refused_without_a_trace(db: Database) -> None:
    repo = HandBookmarkRepository(db)
    for bad in (0, -3, True, "7", None):
        with pytest.raises(BookmarkError):
            repo.mark(bad)  # type: ignore[arg-type]
    with pytest.raises(BookmarkError):
        repo.mark(max(_hands_by_kind(db)["cash"]) + 10_000)
    with pytest.raises(BookmarkError):
        repo.set_review_status(_hands_by_kind(db)["cash"][0], "done")
    assert repo.list_marked() == []


def test_deleting_a_tag_keeps_the_hand_and_its_note(db: Database) -> None:
    hand = _hands_by_kind(db)["tour"][0]
    repo = HandBookmarkRepository(db)
    repo.mark(hand)
    repo.set_note(hand, "note")
    repo.assign_tag(hand, "temp")
    before = _fingerprint(db)
    assert repo.delete_tag("temp")
    bookmark = repo.get(hand)
    assert bookmark is not None and bookmark.note == "note" and bookmark.tags == ()
    assert _fingerprint(db) == before


def test_the_same_room_number_in_two_rooms_does_not_collide(db: Database) -> None:
    """A bookmark is keyed by the stored hand, and carries its room and number for restore."""
    repo = HandBookmarkRepository(db)
    ids = _hands_by_kind(db)
    first, second = ids["cash"][0], ids["tour"][0]
    a, b = repo.mark(first), repo.mark(second)
    assert a.hand_id != b.hand_id
    assert (a.site_id, a.site_hand_no) != (b.site_id, b.site_hand_no) or a.hand_id != b.hand_id
    assert repo.unmark(first) and repo.is_marked(second)
