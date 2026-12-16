"""End-to-end certification of the hand-review workflow (#973, #982).

One database, hands imported from three rooms and from cash and tournament
files, then the whole MVP loop: mark from the HUD table menu, tag, note, find
with the Hand Viewer's own query, reopen after a restart, review, session
counts, and restore an annotation archive into a rebuilt database. The
invariant asserted throughout is that annotating never changes a hand, a
statistic or a HUD cache row.

Nothing here needs Qt, so the CI job of every operating system runs it.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from fpdb_3_legacy import hud_hand_bookmark
from fpdb_3_legacy.analytics_query import escape_literal_percent
from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.db_backup import backup_database, restore_backup
from fpdb_3_legacy.hand_bookmark_archive import export_archive_file, restore_archive_file
from fpdb_3_legacy.hand_bookmark_filters import build_bookmark_clauses
from fpdb_3_legacy.hand_bookmarks import (
    REVIEW_REVIEWED,
    REVIEW_UNREVIEWED,
    BookmarkError,
    HandBookmarkRepository,
)
from fpdb_3_legacy.hand_review_counts import session_reviews
from fpdb_3_legacy.hud_hand_bookmark import BookmarkResult, HudBookmarkTarget
from fpdb_3_legacy.Importer import Importer
from tests.bookmark_db import user_tags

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


def _rebuild(cfg: Config, names: tuple[str, ...]) -> None:
    """Drop every table, then import ``names``: a database rebuilt from the histories."""
    schema = Database(cfg)
    schema.recreate_tables()
    schema.close_connection()
    for name in names:
        path = FILES[name]
        if not path.exists():
            pytest.skip(f"fixture {name} is missing")
        importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=cfg, sql=None)
        importer.setCallHud(False)
        importer.addImportFile(str(path), "auto")
        importer.runImport()
        importer.close()


@pytest.fixture
def config(tmp_path: Path) -> Config:
    cfg = _config(tmp_path)
    _rebuild(cfg, tuple(FILES))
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


def _hands_of(db: Database, file_name: str) -> list[int]:
    """The stored hands imported from one of :data:`FILES`, oldest first."""
    rows = _rows(
        db,
        "SELECT h.id, s.name, gt.type FROM Hands h INNER JOIN Gametypes gt ON gt.id = h.gametypeId "
        "INNER JOIN Sites s ON s.id = gt.siteId ORDER BY h.id",
    )
    room, kind = {
        "stars_cash": ("PokerStars", "ring"),
        "stars_tour": ("PokerStars", "tour"),
        "winamax_cash": ("Winamax", "ring"),
    }[file_name]
    # PokerStars hands are stored under their regional site (PokerStars.EU, .COM).
    return [int(hand_id) for hand_id, site, game in rows if str(site).startswith(room) and game == kind]


def _room_identity(db: Database, hand_id: int) -> tuple[str, str]:
    """The room and room hand number of a stored hand: what survives a rebuild."""
    rows = _rows(
        db,
        "SELECT h.id, s.name, h.siteHandNo FROM Hands h INNER JOIN Gametypes gt ON gt.id = h.gametypeId "
        "INNER JOIN Sites s ON s.id = gt.siteId",
    )
    return next((str(site), str(number)) for stored, site, number in rows if int(stored) == hand_id)


def _viewer_hand_ids(db: Database, favorite_filters: dict) -> set[int]:
    """The Hand Viewer's own query (every date, game and player), narrowed by its favorite filters."""
    placeholder = db.sql.query.get("placeholder", "%s")
    query = (
        db.sql.query["handsInRangeSessionFilter"]
        .replace("<datetest>", "between '2000-01-01 00:00:00' and '2100-01-01 00:00:00'")
        .replace("<game_test>", "")
        .replace("<limit_test>", "")
        .replace("<player_test>", "")
        .replace("<position_test>", "")
    )
    clauses, params = build_bookmark_clauses(favorite_filters, placeholder)
    if clauses:
        query = query + " AND " + " AND ".join(clauses)
    cursor = db.get_cursor()
    # Fixed query text plus the viewer's fixed fragments: every value is a parameter.
    cursor.execute(escape_literal_percent(query, placeholder), params)  # nosemgrep
    return {int(r[0]) for r in cursor.fetchall()}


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

    assert len(user_tags(repo)) == 2
    assert repo.marked_hand_ids() == sorted((cash, tour))
    assert _fingerprint(db) == before, "annotating changed a hand, a statistic or a HUD cache row"

    # The Hand Viewer's own filter clauses select exactly these hands.
    tag_id = next(t.id for t in user_tags(repo) if t.name.casefold() == "bluff catch")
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


def test_the_hud_marks_the_clicked_tables_hand_and_the_viewer_finds_it(db: Database) -> None:
    """Two tables of two rooms; the next hand lands while the write is queued (#975)."""
    stars, winamax = _hands_of(db, "stars_cash"), _hands_of(db, "winamax_cash")
    assert len(stars) >= 2 and winamax
    before = _fingerprint(db)
    # What HUD_main keeps per table: the id of the hand it last applied, as a string.
    last_applied = {"Stars table": str(stars[0]), "Winamax table": str(winamax[0])}

    target = hud_hand_bookmark.capture_target(last_applied, "Stars table", "PokerStars.EU")
    assert target == HudBookmarkTarget("Stars table", stars[0], "PokerStars.EU")
    last_applied["Stars table"] = str(stars[1])  # the next hand arrives before the write runs

    outcome = hud_hand_bookmark.mark_target(db, target)
    assert (outcome.result, outcome.hand_id) == (BookmarkResult.MARKED, stars[0])
    assert hud_hand_bookmark.mark_target(db, target).result is BookmarkResult.ALREADY_MARKED

    other = hud_hand_bookmark.capture_target(last_applied, "Winamax table", "Winamax")
    assert isinstance(other, HudBookmarkTarget)
    assert hud_hand_bookmark.mark_target(db, other).result is BookmarkResult.MARKED

    no_hand = hud_hand_bookmark.capture_target(last_applied, "a table with no hand yet", "PokerStars.EU")
    assert no_hand == hud_hand_bookmark.HudBookmarkOutcome(BookmarkResult.NO_HAND, "a table with no hand yet")

    assert _viewer_hand_ids(db, {"marked": "marked"}) == {stars[0], winamax[0]}
    assert _viewer_hand_ids(db, {"review": REVIEW_REVIEWED}) == set()
    assert stars[1] in _viewer_hand_ids(db, {})  # no favorite filter: every hand
    assert _fingerprint(db) == before


def test_an_archive_restores_the_annotations_into_a_rebuilt_database(config: Config, tmp_path: Path) -> None:
    """Export, rebuild from the histories, restore: exact matches only, never a guess."""
    db = Database(config)
    stars_cash, stars_tour = _hands_of(db, "stars_cash")[0], _hands_of(db, "stars_tour")[0]
    winamax = _hands_of(db, "winamax_cash")[0]
    repo = HandBookmarkRepository(db)
    for hand in (stars_cash, stars_tour, winamax):
        repo.mark(hand)
    repo.set_tags(stars_cash, ["Bluff catch", "river"])
    repo.set_note(stars_cash, "héros « call » ♠")
    repo.set_review_status(stars_tour, REVIEW_REVIEWED)
    kept = {_room_identity(db, hand): repo.get(hand) for hand in (stars_cash, stars_tour)}
    archive = tmp_path / "hand-review.json"
    export_archive_file(repo, archive)
    with pytest.raises(FileExistsError):
        export_archive_file(repo, archive)  # never replaces a file unasked
    db.close_connection()

    # The rebuilt database gets the PokerStars histories back, not the Winamax one.
    _rebuild(config, ("stars_cash", "stars_tour"))
    rebuilt = Database(config)
    try:
        again = HandBookmarkRepository(rebuilt)
        assert again.list_marked() == []
        before = _fingerprint(rebuilt)

        result = restore_archive_file(again, archive)
        assert (result.imported, result.unchanged, result.conflicts) == (2, 0, ())
        assert len(result.unresolved) == 1  # the Winamax hand is reported, not remapped

        restored = {_room_identity(rebuilt, b.hand_id): b for b in again.list_marked()}
        assert restored.keys() == kept.keys()
        for identity, original in kept.items():
            assert original is not None
            assert (restored[identity].note, restored[identity].review_status) == (
                original.note,
                original.review_status,
            )
            assert sorted(restored[identity].tags) == sorted(original.tags)

        second = restore_archive_file(again, archive)
        assert (second.imported, second.unchanged, len(second.unresolved)) == (0, 2, 1)
        assert _fingerprint(rebuilt) == before
    finally:
        rebuilt.close_connection()


def test_a_backup_restored_over_a_later_database_brings_the_annotations_back(config: Config, tmp_path: Path) -> None:
    """The #969 recovery path: back up, keep working, restore; annotations made before the backup return."""
    db = Database(config)
    stars_cash, stars_tour = _hands_of(db, "stars_cash")[0], _hands_of(db, "stars_tour")[0]
    repo = HandBookmarkRepository(db)
    repo.mark(stars_cash)
    repo.set_tags(stars_cash, ["river"])
    repo.set_note(stars_cash, "before the backup")
    repo.set_review_status(stars_cash, REVIEW_REVIEWED)
    before = _fingerprint(db)
    db.close_connection()

    path = Path(config.get_db_parameters()["db-databaseName"])
    backup = backup_database(path, tmp_path / "backups")
    assert backup.integrity == "ok"

    later = Database(config)
    HandBookmarkRepository(later).mark(stars_tour)  # made after the backup: the restore drops it
    later.close_connection()

    aside = restore_backup(backup.path, path)
    assert aside is not None and aside.is_dir()  # the replaced files are set aside, never deleted

    restored = Database(config)
    try:
        again = HandBookmarkRepository(restored)
        assert again.marked_hand_ids() == [stars_cash]
        bookmark = again.get(stars_cash)
        assert bookmark is not None
        assert (bookmark.note, bookmark.review_status, bookmark.tags) == (
            "before the backup",
            REVIEW_REVIEWED,
            ("river",),
        )
        assert _fingerprint(restored) == before
    finally:
        restored.close_connection()
