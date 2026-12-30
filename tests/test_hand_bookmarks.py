"""Persistent hand bookmarks: schema, repository and idempotence (#973, #974)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from fpdb_3_legacy import hand_bookmarks as hb
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.hand_bookmark_archive import export_archive_file, restore_archive_file
from fpdb_3_legacy.hand_bookmarks import BookmarkError, HandBookmarkRepository
from fpdb_3_legacy.SQL import Sql
from fpdb_3_legacy.sql_schema_bookmark import bookmark_schema_queries
from tests.bookmark_db import open_bookmark_db, user_tags

TABLES = ("HandBookmarks", "HandTags", "HandBookmarkTags")


@pytest.fixture
def db(tmp_path: Path) -> Iterator[Database]:
    yield from open_bookmark_db(tmp_path)


def _tables(db: Database) -> set[str]:
    cursor = db.get_cursor()
    cursor.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    return {str(r[0]) for r in cursor.fetchall()}


def _hand_ids(db: Database) -> list[int]:
    cursor = db.get_cursor()
    cursor.execute("SELECT id FROM Hands ORDER BY id")
    return [int(r[0]) for r in cursor.fetchall()]


def _count(db: Database, table: str) -> int:
    statements = {
        "HandBookmarks": "SELECT COUNT(*) FROM HandBookmarks",
        "HandTags": "SELECT COUNT(*) FROM HandTags",
        "HandBookmarkTags": "SELECT COUNT(*) FROM HandBookmarkTags",
        "Hands": "SELECT COUNT(*) FROM Hands",
        "HudCache": "SELECT COUNT(*) FROM HudCache",
    }
    cursor = db.get_cursor()
    cursor.execute(statements[table])
    return int(cursor.fetchone()[0])


def test_the_schema_is_created_on_every_backend() -> None:
    for backend in ("mysql", "postgresql", "sqlite"):
        queries = bookmark_schema_queries(backend)
        assert {"createHandBookmarksTable", "createHandTagsTable", "createHandBookmarkTagsTable"} <= queries.keys()
        assert queries.items() <= Sql(db_server=backend).query.items()
        assert "UNIQUE" in queries["createHandBookmarksTable"]
        assert "handId" in queries["createHandBookmarksTable"]
        assert not any("<" in ddl for ddl in queries.values()), "an unreplaced template token"
    assert "BIGSERIAL" in bookmark_schema_queries("postgresql")["createHandBookmarksTable"]
    assert "AUTO_INCREMENT" in bookmark_schema_queries("mysql")["createHandBookmarksTable"]


def test_a_fresh_database_has_the_tables_and_migration_is_repeatable(db: Database) -> None:
    assert {"HandBookmarks", "HandTags", "HandBookmarkTags"} <= _tables(db)
    db.ensure_feature_tables()
    db.ensure_feature_tables()
    assert _count(db, "HandBookmarks") == 0


def test_an_older_database_gains_the_tables_without_losing_hands(db: Database) -> None:
    hands = _count(db, "Hands")
    cursor = db.get_cursor()
    cursor.execute("DROP TABLE HandBookmarkTags")
    cursor.execute("DROP TABLE HandTags")
    cursor.execute("DROP TABLE HandBookmarks")
    db.commit()
    db.ensure_feature_tables()
    assert {"HandBookmarks", "HandTags", "HandBookmarkTags"} <= _tables(db)
    assert _count(db, "Hands") == hands > 0


def test_marking_twice_makes_one_bookmark(db: Database) -> None:
    repo = HandBookmarkRepository(db)
    hand_id = _hand_ids(db)[0]
    first = repo.mark(hand_id)
    second = repo.mark(hand_id)
    assert first.id == second.id
    assert _count(db, "HandBookmarks") == 1
    assert repo.is_marked(hand_id)
    assert first.review_status == hb.REVIEW_UNREVIEWED
    assert first.source == hb.SOURCE_MANUAL
    assert first.site_hand_no


def test_confirmed_finding_appends_without_changing_review_or_tags(db: Database) -> None:
    repo = HandBookmarkRepository(db)
    hand_id = _hand_ids(db)[0]
    repo.append_note_if_unchanged(hand_id, None, "First finding")
    repo.set_review_status(hand_id, hb.REVIEW_REVIEWED)
    tag = repo.create_tag("Study")
    repo.set_tag_ids(hand_id, (tag.id,))
    repo.append_note_if_unchanged(hand_id, "First finding", "Second finding")
    saved = repo.get(hand_id)
    assert saved.note == "First finding\n\nSecond finding"
    assert saved.review_status == hb.REVIEW_REVIEWED
    assert saved.tags == ("Study",)
    with pytest.raises(BookmarkError):
        repo.append_note_if_unchanged(hand_id, "First finding", "Stale finding")
    assert repo.get(hand_id).note == saved.note


def test_the_room_identity_is_recorded(db: Database) -> None:
    hand_id = _hand_ids(db)[0]
    cursor = db.get_cursor()
    cursor.execute(
        "SELECT g.siteId, h.siteHandNo FROM Hands h INNER JOIN Gametypes g ON g.id = h.gametypeId WHERE h.id = ?",
        (hand_id,),
    )
    site_id, site_hand_no = cursor.fetchone()
    bookmark = HandBookmarkRepository(db).mark(hand_id)
    assert (bookmark.site_id, bookmark.site_hand_no) == (site_id, str(site_hand_no))


def test_unmark_and_mark(db: Database) -> None:
    repo = HandBookmarkRepository(db)
    first, second = _hand_ids(db)[:2]
    repo.mark(first)
    repo.mark(second)
    assert repo.unmark(first) is True
    assert not repo.is_marked(first)
    assert repo.is_marked(second)
    assert repo.unmark(first) is False
    assert repo.marked_among([first, second]) == {second}


def test_unmark_removes_the_note_and_links_but_keeps_the_tag(db: Database) -> None:
    repo = HandBookmarkRepository(db)
    hand_id = _hand_ids(db)[0]
    repo.mark(hand_id)
    repo.set_note(hand_id, "hero call")
    repo.assign_tag(hand_id, "bluff")
    repo.unmark(hand_id)
    assert repo.get(hand_id) is None
    assert _count(db, "HandBookmarkTags") == 0
    # "bluff" is the default "Bluff" preset: one tag, whatever the spelling (#1082).
    assert [tag.name for tag in repo.list_tags() if tag.name.casefold() == "bluff"] == ["Bluff"]


def test_a_hand_that_is_not_stored_or_a_malformed_id_is_refused(db: Database) -> None:
    repo = HandBookmarkRepository(db)
    with pytest.raises(BookmarkError):
        repo.mark(10**9)
    for bad in (0, -3, "7", None, True, 1.5):
        with pytest.raises(BookmarkError):
            repo.mark(bad)  # type: ignore[arg-type]
    assert _count(db, "HandBookmarks") == 0


def test_note_status_and_unicode_round_trip_across_a_restart(db: Database) -> None:
    repo = HandBookmarkRepository(db)
    hand_id = _hand_ids(db)[0]
    repo.mark(hand_id)
    repo.set_note(hand_id, "Relance € très « spéciale » 日本語 ♠")
    repo.set_review_status(hand_id, hb.REVIEW_REVIEWED)
    repo.assign_tag(hand_id, "Bluff catch ☂")

    db.close_connection()
    reopened = Database(db.test_config)  # type: ignore[attr-defined]
    again = HandBookmarkRepository(reopened).get(hand_id)
    reopened.close_connection()
    assert again is not None
    assert again.note == "Relance € très « spéciale » 日本語 ♠"
    assert again.review_status == hb.REVIEW_REVIEWED
    assert again.tags == ("Bluff catch ☂",)


def test_annotation_archive_round_trips_unicode_without_fpdb_row_ids(db: Database, tmp_path: Path) -> None:
    repo = HandBookmarkRepository(db)
    hand_id = _hand_ids(db)[0]
    repo.mark(hand_id)
    repo.set_note(hand_id, "Relance € très « spéciale » 日本語 ♠")
    repo.set_review_status(hand_id, hb.REVIEW_REVIEWED)
    repo.create_tag("Bluff catch ☂", color="#123abc", description="Value / bluff mix 日本語")
    repo.assign_tag(hand_id, "Bluff catch ☂")
    repo.create_tag("not assigned", description="Preserve tag catalog too")

    archive_path = tmp_path / "hand-review.json"
    assert export_archive_file(repo, archive_path) > 0
    payload = archive_path.read_text(encoding="utf-8")
    assert "日本語" in payload and "hand_id" not in payload and '"scope": "fpdb-database"' in payload
    with pytest.raises(FileExistsError):
        export_archive_file(repo, archive_path)

    repo.unmark(hand_id)
    restored = restore_archive_file(repo, archive_path)
    assert (restored.imported, restored.unchanged, restored.unresolved, restored.conflicts) == (1, 0, (), ())
    repeated = restore_archive_file(repo, archive_path)
    assert (repeated.imported, repeated.unchanged, repeated.unresolved, repeated.conflicts) == (0, 1, (), ())
    bookmark = repo.get(hand_id)
    assert bookmark is not None
    assert (bookmark.note, bookmark.review_status, bookmark.tags) == (
        "Relance € très « spéciale » 日本語 ♠",
        hb.REVIEW_REVIEWED,
        ("Bluff catch ☂",),
    )
    assert [(tag.name, tag.color, tag.description) for tag in user_tags(repo)] == [
        ("Bluff catch ☂", "#123abc", "Value / bluff mix 日本語"),
        ("not assigned", None, "Preserve tag catalog too"),
    ]


def test_archive_restore_does_not_overwrite_different_annotations(db: Database, tmp_path: Path) -> None:
    repo = HandBookmarkRepository(db)
    hand_id = _hand_ids(db)[0]
    repo.mark(hand_id)
    repo.set_note(hand_id, "annotation from another backup")
    archive = repo.export_archive()
    archive["bookmarks"][0]["note"] = "new archive note"
    path = tmp_path / "conflict.json"
    path.write_text(json.dumps(archive), encoding="utf-8")

    result = restore_archive_file(repo, path)
    assert result.imported == 0 and result.unchanged == 0 and not result.unresolved
    assert result.conflicts[0]["reason"] == "existing annotation differs; it was kept"
    assert repo.get(hand_id).note == "annotation from another backup"  # type: ignore[union-attr]


def test_archive_restore_reports_missing_hands_without_guessing(db: Database) -> None:
    repo = HandBookmarkRepository(db)
    hand_id = _hand_ids(db)[0]
    repo.mark(hand_id)
    archive = repo.export_archive()
    repo.unmark(hand_id)
    # Keep a real room hand number but claim another room with the same code.
    # The importer must not attach the annotation by number alone.
    archive["bookmarks"][0]["hand"]["site_name"] = "PokerStars nonexistent regional skin"
    result = repo.restore_archive(archive)
    assert result.imported == 0 and result.unchanged == 0 and not result.conflicts
    assert result.unresolved[0]["reason"] == "matching hand is not stored"
    assert _count(db, "HandBookmarks") == 0


def test_archive_keeps_duplicate_live_and_orphan_room_identities(db: Database) -> None:
    repo = HandBookmarkRepository(db)
    hand_id = _hand_ids(db)[0]
    live = repo.mark(hand_id)
    repo.set_note(hand_id, "current annotation")
    cursor = db.get_cursor()
    cursor.execute(
        "INSERT INTO HandBookmarks (handId, siteId, siteHandNo, note, reviewStatus, source) VALUES (?, ?, ?, ?, ?, ?)",
        (999999, live.site_id, int(live.site_hand_no), "orphan annotation", hb.REVIEW_UNREVIEWED, hb.SOURCE_MANUAL),
    )
    db.commit()

    archive = repo.export_archive()
    assert len(archive["bookmarks"]) == 2
    result = repo.restore_archive(archive)
    assert result.imported == 0 and result.unchanged == 0 and not result.unresolved
    assert len(result.conflicts) == 2
    assert all("multiple annotations" in conflict["reason"] for conflict in result.conflicts)
    assert repo.get(hand_id).note == "current annotation"  # type: ignore[union-attr]
    assert [bookmark.note for bookmark in repo.find_orphans()] == ["orphan annotation"]


def test_a_failed_archive_restore_rolls_back_tags_and_bookmarks(db: Database, monkeypatch) -> None:
    repo = HandBookmarkRepository(db)
    hand_id = _hand_ids(db)[0]
    source = HandBookmarkRepository(db)
    source.mark(hand_id)
    source.assign_tag(hand_id, "restore me")
    archive = source.export_archive()
    source.unmark(hand_id)
    archive["tags"][0]["name"] = "restored atomically"
    archive["bookmarks"][0]["tags"] = ["restored atomically"]
    real_run = repo._run

    def failing(statement: str, params: tuple = ()):
        if statement == "tag_link_insert":
            raise RuntimeError("write failure")
        return real_run(statement, params)

    monkeypatch.setattr(repo, "_run", failing)
    with pytest.raises(RuntimeError, match="write failure"):
        repo.restore_archive(archive)
    monkeypatch.undo()
    assert _count(db, "HandBookmarks") == 0
    assert [tag.name for tag in user_tags(repo)] == ["restore me"]
    assert _count(db, "HandBookmarkTags") == 0


def test_an_unknown_review_status_is_refused(db: Database) -> None:
    repo = HandBookmarkRepository(db)
    hand_id = _hand_ids(db)[0]
    repo.mark(hand_id)
    with pytest.raises(BookmarkError):
        repo.set_review_status(hand_id, "done")
    with pytest.raises(BookmarkError):
        repo.list_marked(review_status="done")
    assert repo.get(hand_id).review_status == hb.REVIEW_UNREVIEWED  # type: ignore[union-attr]


def test_annotating_a_hand_that_is_not_marked_is_refused(db: Database) -> None:
    repo = HandBookmarkRepository(db)
    hand_id = _hand_ids(db)[0]
    with pytest.raises(BookmarkError):
        repo.set_note(hand_id, "x")
    with pytest.raises(BookmarkError):
        repo.assign_tag(hand_id, "x")


def test_tags_are_unique_by_normalized_name_and_renaming_keeps_assignments(db: Database) -> None:
    repo = HandBookmarkRepository(db)
    first, second = _hand_ids(db)[:2]
    repo.mark(first)
    repo.mark(second)
    repo.assign_tag(first, "Bluff")
    repo.assign_tag(second, "  bluff ")
    assert [tag.name for tag in repo.list_tags() if tag.name.casefold() == "bluff"] == ["Bluff"]

    repo.create_tag("Value")
    with pytest.raises(BookmarkError):
        repo.rename_tag("Bluff", "VALUE")
    repo.rename_tag("Bluff", "Hero call")
    assert repo.get(first).tags == ("Hero call",)  # type: ignore[union-attr]
    assert repo.get(second).tags == ("Hero call",)  # type: ignore[union-attr]
    with pytest.raises(BookmarkError):
        repo.rename_tag("missing", "other")
    for bad in ("", "   ", "x" * 65, "ß" * 33):
        with pytest.raises(BookmarkError):
            repo.create_tag(bad)


def test_deleting_a_tag_keeps_the_bookmark_and_its_note(db: Database) -> None:
    repo = HandBookmarkRepository(db)
    hand_id = _hand_ids(db)[0]
    repo.mark(hand_id)
    repo.set_note(hand_id, "keep me")
    repo.assign_tag(hand_id, "a")
    repo.assign_tag(hand_id, "b")
    repo.assign_tag(hand_id, "b")
    assert repo.delete_tag("A") is True
    assert repo.delete_tag("A") is False
    bookmark = repo.get(hand_id)
    assert bookmark is not None
    assert (bookmark.note, bookmark.tags) == ("keep me", ("b",))
    assert _count(db, "Hands") > 0
    repo.unassign_tag(hand_id, "b")
    assert not repo.get(hand_id).tags  # type: ignore[union-attr]


def test_listing_filters_by_status_and_reads_tags_in_bulk(db: Database) -> None:
    repo = HandBookmarkRepository(db)
    ids = _hand_ids(db)[:3]
    for hand_id in ids:
        repo.mark(hand_id)
    repo.set_review_status(ids[1], hb.REVIEW_REVIEWED)
    repo.assign_tag(ids[0], "x")
    repo.assign_tag(ids[0], "y")
    assert repo.marked_hand_ids() == ids
    assert repo.marked_hand_ids(review_status=hb.REVIEW_REVIEWED) == [ids[1]]
    assert repo.marked_hand_ids(review_status=hb.REVIEW_UNREVIEWED) == [ids[0], ids[2]]
    assert repo.list_marked()[0].tags == ("x", "y")
    many = list(range(1, 1200))
    assert repo.marked_among(many) == set(ids) & set(many)


def test_a_failed_write_rolls_back(db: Database, monkeypatch) -> None:
    repo = HandBookmarkRepository(db)
    hand_id = _hand_ids(db)[0]
    repo.mark(hand_id)
    real_run = repo._run

    def failing(statement: str, params: tuple = ()):
        if statement == "tag_link_insert":
            raise RuntimeError("disk")
        return real_run(statement, params)

    monkeypatch.setattr(repo, "_run", failing)
    with pytest.raises(RuntimeError):
        repo.assign_tag(hand_id, "x")
    monkeypatch.undo()
    assert not repo.get(hand_id).tags  # type: ignore[union-attr]


def test_a_bookmark_changes_no_hand_or_hud_cache_row(db: Database) -> None:
    repo = HandBookmarkRepository(db)
    cursor = db.get_cursor()
    cursor.execute("SELECT COUNT(*), COALESCE(SUM(totalProfit), 0) FROM HandsPlayers")
    before = (_count(db, "Hands"), _count(db, "HudCache"), tuple(cursor.fetchone()))
    for hand_id in _hand_ids(db)[:3]:
        repo.mark(hand_id)
        repo.set_note(hand_id, "n")
    cursor = db.get_cursor()
    cursor.execute("SELECT COUNT(*), COALESCE(SUM(totalProfit), 0) FROM HandsPlayers")
    assert (_count(db, "Hands"), _count(db, "HudCache"), tuple(cursor.fetchone())) == before


def test_an_orphan_is_reported_not_relinked(db: Database) -> None:
    repo = HandBookmarkRepository(db)
    hand_id = _hand_ids(db)[0]
    marked = repo.mark(hand_id)
    cursor = db.get_cursor()
    cursor.execute("UPDATE HandBookmarks SET handId = 999999 WHERE id = ?", (marked.id,))
    db.commit()
    orphans = repo.find_orphans()
    assert [o.site_hand_no for o in orphans] == [marked.site_hand_no]
    assert repo.is_marked(hand_id) is False


def test_the_same_room_number_on_two_sites_does_not_collide(db: Database) -> None:
    repo = HandBookmarkRepository(db)
    first = repo.mark(_hand_ids(db)[0])
    cursor = db.get_cursor()
    cursor.execute("SELECT id FROM Sites WHERE id <> ?", (first.site_id,))
    other_site = int(cursor.fetchone()[0])
    cursor.execute(
        "INSERT INTO HandBookmarks (handId, siteId, siteHandNo, note, reviewStatus, source) VALUES (?, ?, ?, '', ?, ?)",
        (777777, other_site, first.site_hand_no, hb.REVIEW_UNREVIEWED, hb.SOURCE_MANUAL),
    )
    db.commit()
    assert _count(db, "HandBookmarks") == 2
    assert len(repo.list_marked()) == 1, "only the first is on a stored hand"
    assert len(repo.find_orphans()) == 1


def _reused_id(db: Database, hand_id: int) -> int:
    """Make the bookmark of ``hand_id`` look made on another hand, as after an id is reused."""
    cursor = db.get_cursor()
    cursor.execute("UPDATE HandBookmarks SET siteHandNo = 'a-hand-from-before' WHERE handId = ?", (hand_id,))
    db.commit()
    return hand_id


def test_a_reused_hand_id_does_not_inherit_the_old_bookmark(db: Database) -> None:
    repo = HandBookmarkRepository(db)
    hand_id = _hand_ids(db)[0]
    repo.mark(hand_id)
    repo.set_note(hand_id, "about the old hand")
    repo.assign_tag(hand_id, "old")
    _reused_id(db, hand_id)

    assert not repo.is_marked(hand_id)
    assert repo.get(hand_id) is None
    assert repo.marked_among([hand_id]) == set()
    assert repo.marked_hand_ids() == []
    assert repo.unmark(hand_id) is False
    with pytest.raises(BookmarkError):
        repo.set_note(hand_id, "x")
    orphans = repo.find_orphans()
    assert [(o.hand_id, o.note, o.tags) for o in orphans] == [(hand_id, "about the old hand", ("old",))]


def test_marking_over_an_orphan_is_refused_until_it_is_discarded(db: Database) -> None:
    repo = HandBookmarkRepository(db)
    hand_id = _hand_ids(db)[0]
    repo.mark(hand_id)
    _reused_id(db, hand_id)

    with pytest.raises(BookmarkError):
        repo.mark(hand_id)
    live = repo.mark(_hand_ids(db)[1])
    assert repo.discard_orphan(live.id) is False, "a live bookmark is not an orphan"
    assert repo.discard_orphan(repo.find_orphans()[0].id) is True
    assert repo.find_orphans() == []
    assert repo.mark(hand_id).site_hand_no != "a-hand-from-before"
    assert _count(db, "HandBookmarks") == 2


def test_the_room_hand_number_has_the_type_of_hands_on_every_backend() -> None:
    """PostgreSQL refuses to compare a bigint with a varchar, so the identity column must match Hands."""
    for backend in ("mysql", "postgresql", "sqlite"):
        ddl = bookmark_schema_queries(backend)["createHandBookmarksTable"]
        line = next(part for part in ddl.splitlines() if "siteHandNo" in part)
        assert "VARCHAR" not in line
    assert "siteHandNo BIGINT" in bookmark_schema_queries("postgresql")["createHandBookmarksTable"]
    assert "siteHandNo BIGINT" in bookmark_schema_queries("mysql")["createHandBookmarksTable"]


def test_the_tag_key_compares_bytes_on_mysql() -> None:
    assert "COLLATE utf8mb4_bin" in bookmark_schema_queries("mysql")["createHandTagsTable"]


# -- Hand Viewer filters (#976) ----------------------------------------------


def _filtered_ids(db: Database, **filters: object) -> list[int]:
    from fpdb_3_legacy.hand_bookmark_filters import build_bookmark_clauses

    clauses, params = build_bookmark_clauses(filters, "?")
    where = " AND ".join(["1 = 1", *clauses])
    cursor = db.get_cursor()
    cursor.execute(  # nosemgrep
        "SELECT DISTINCT h.id FROM Hands h INNER JOIN Gametypes gt ON gt.id = h.gametypeId WHERE "
        + where
        + " ORDER BY h.id",
        params,
    )
    return [int(r[0]) for r in cursor.fetchall()]


def test_without_review_filters_no_condition_is_added(db: Database) -> None:
    from fpdb_3_legacy.hand_bookmark_filters import bookmark_filters_active, build_bookmark_clauses

    assert build_bookmark_clauses({}, "?") == ([], ())
    assert not bookmark_filters_active({"marked": "all", "review": "all", "tag_ids": []})
    assert _filtered_ids(db) == _hand_ids(db)


def test_marked_only_returns_exactly_the_live_favorites(db: Database) -> None:
    ids = _hand_ids(db)
    repo = HandBookmarkRepository(db)
    repo.mark(ids[0])
    repo.mark(ids[2])

    assert _filtered_ids(db, marked="marked") == [ids[0], ids[2]]


def test_an_orphan_bookmark_is_not_a_favorite_in_the_filter(db: Database) -> None:
    ids = _hand_ids(db)
    HandBookmarkRepository(db).mark(ids[0])
    cursor = db.get_cursor()
    cursor.execute("UPDATE HandBookmarks SET siteHandNo = siteHandNo + 1")
    db.commit()

    assert _filtered_ids(db, marked="marked") == []


def test_review_status_selects_to_review_or_reviewed(db: Database) -> None:
    ids = _hand_ids(db)
    repo = HandBookmarkRepository(db)
    repo.mark(ids[0])
    repo.mark(ids[1])
    repo.set_review_status(ids[1], hb.REVIEW_REVIEWED)

    assert _filtered_ids(db, review="unreviewed") == [ids[0]]
    assert _filtered_ids(db, review="reviewed") == [ids[1]]
    assert _filtered_ids(db, marked="marked") == [ids[0], ids[1]]


def test_tags_combine_as_any_or_all_without_duplicate_rows(db: Database) -> None:
    ids = _hand_ids(db)
    repo = HandBookmarkRepository(db)
    for hand_id in ids[:3]:
        repo.mark(hand_id)
    alice = repo.create_tag("alice").id
    bob = repo.create_tag("bob").id
    repo.assign_tag(ids[0], "alice")
    repo.assign_tag(ids[1], "alice")
    repo.assign_tag(ids[1], "bob")
    repo.assign_tag(ids[2], "bob")

    assert _filtered_ids(db, tag_ids=[alice]) == [ids[0], ids[1]]
    assert _filtered_ids(db, tag_ids=[alice, bob], tag_mode="any") == [ids[0], ids[1], ids[2]]
    assert _filtered_ids(db, tag_ids=[alice, bob], tag_mode="all") == [ids[1]]
    cursor = db.get_cursor()
    cursor.execute("SELECT COUNT(*) FROM HandBookmarkTags")
    assert int(cursor.fetchone()[0]) == 4


def test_tag_status_and_marked_filters_combine(db: Database) -> None:
    ids = _hand_ids(db)
    repo = HandBookmarkRepository(db)
    for hand_id in ids[:2]:
        repo.mark(hand_id)
        repo.create_tag("study")
        repo.assign_tag(hand_id, "study")
    repo.set_review_status(ids[1], hb.REVIEW_REVIEWED)
    study = repo.create_tag("study").id

    assert _filtered_ids(db, marked="marked", review="reviewed", tag_ids=[study]) == [ids[1]]
    assert _filtered_ids(db, review="unreviewed", tag_ids=[study]) == [ids[0]]


def test_an_unknown_tag_matches_nothing_and_bad_values_are_refused(db: Database) -> None:
    from fpdb_3_legacy.hand_bookmark_filters import build_bookmark_clauses

    HandBookmarkRepository(db).mark(_hand_ids(db)[0])
    assert _filtered_ids(db, tag_ids=[999]) == []
    for bad in ({"marked": "x"}, {"review": "x"}, {"tag_mode": "x"}):
        with pytest.raises(ValueError):
            build_bookmark_clauses(bad, "?")
    with pytest.raises(ValueError):
        build_bookmark_clauses({}, "$1")


def test_a_deleted_tag_id_is_never_handed_out_again(db) -> None:  # noqa: F811
    repo = HandBookmarkRepository(db)
    gone = repo.create_tag("old")
    assert repo.delete_tag("old")

    fresh = repo.create_tag("new")

    assert fresh.id != gone.id


def test_the_migration_makes_an_existing_tag_table_keep_its_ids_and_stop_recycling(db) -> None:  # noqa: F811
    repo = HandBookmarkRepository(db)
    cursor = db.get_cursor()
    # An older database: the bare INTEGER PRIMARY KEY table, with two tags.
    cursor.execute("DROP TABLE HandTags")
    cursor.execute(
        "CREATE TABLE HandTags (id INTEGER PRIMARY KEY, name VARCHAR(64) NOT NULL, "
        "nameKey VARCHAR(64) NOT NULL UNIQUE, color VARCHAR(7), description TEXT, createdTs timestamp)"
    )
    cursor.execute("INSERT INTO HandTags (id, name, nameKey) VALUES (3, 'Bluff', 'bluff'), (7, 'Hero', 'hero')")
    db.commit()

    db._ensure_handtags_never_reuse_ids()  # noqa: SLF001

    assert sorted((t.id, t.name) for t in repo.list_tags()) == [(3, "Bluff"), (7, "Hero")]
    repo.delete_tag("Hero")
    assert repo.create_tag("Other").id > 7
    db._ensure_handtags_never_reuse_ids()  # noqa: SLF001  # a second pass changes nothing
    assert sorted(t.name for t in repo.list_tags()) == ["Bluff", "Other"]


def test_the_tag_id_migration_leaves_other_backends_and_a_missing_table_alone(db, monkeypatch) -> None:  # noqa: F811
    monkeypatch.setattr(db, "backend", db.MYSQL_INNODB)
    db._ensure_handtags_never_reuse_ids()  # noqa: SLF001  # not SQLite: nothing is touched
    monkeypatch.undo()

    db.get_cursor().execute("DROP TABLE HandTags")
    db.commit()
    db._ensure_handtags_never_reuse_ids()  # noqa: SLF001  # no table yet: nothing to rebuild


def test_a_failed_tag_id_migration_rolls_back_and_keeps_the_tags(db, monkeypatch) -> None:  # noqa: F811
    cursor = db.get_cursor()
    cursor.execute("DROP TABLE HandTags")
    cursor.execute(
        "CREATE TABLE HandTags (id INTEGER PRIMARY KEY, name VARCHAR(64) NOT NULL, "
        "nameKey VARCHAR(64) NOT NULL UNIQUE, color VARCHAR(7), description TEXT, createdTs timestamp)"
    )
    cursor.execute("INSERT INTO HandTags (id, name, nameKey) VALUES (5, 'Bluff', 'bluff')")
    db.commit()
    queries = db.sql.query
    monkeypatch.setitem(queries, "createHandTagsTable", "CREATE TABLE broken (")  # the rebuild fails half-way

    db._ensure_handtags_never_reuse_ids()  # noqa: SLF001

    monkeypatch.undo()
    # The rebuild failed half-way, so the table is still shaped as the older schema
    # made it: read it with a statement that names only the columns it has.
    statements = {"tags": "SELECT id, name FROM HandTags ORDER BY id"}
    cursor = db.get_cursor()
    cursor.execute(statements["tags"])
    assert [tuple(row) for row in cursor.fetchall()] == [(5, "Bluff")]

def test_confirmed_finding_does_not_overwrite_a_concurrent_note(db: Database, monkeypatch) -> None:
    repo = HandBookmarkRepository(db)
    hand_id = _hand_ids(db)[0]
    repo.mark(hand_id)
    repo.set_note(hand_id, "original")
    run = repo._run

    def change_before_update(name, params=()):
        if name == "bookmark_set_note_if_unchanged":
            repo.set_note(hand_id, "changed elsewhere")
        return run(name, params)

    monkeypatch.setattr(repo, "_run", change_before_update)
    with pytest.raises(BookmarkError):
        repo.append_note_if_unchanged(hand_id, "original", "finding")
    assert repo.get(hand_id).note == "changed elsewhere"
