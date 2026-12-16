"""The tag catalogue of #1082: defaults, ownership scope, metadata, order and archives."""

from __future__ import annotations

import logging
from collections.abc import Iterator, Sequence
from pathlib import Path

import pytest

from fpdb_3_legacy import database_migrations
from fpdb_3_legacy import hand_bookmarks as hb
from fpdb_3_legacy.analytics_review_filters import missing_tag_ids
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.database_migrations import HANDTAGS_CATALOG_COLUMNS
from fpdb_3_legacy.db_backup import backup_database, restore_backup
from fpdb_3_legacy.hand_annotation_model import (
    BOOKMARK_ARCHIVE_FORMAT,
    TAG_ICON_GENERIC,
    TAG_ICON_KEYS,
    normalize_tag_name,
)
from fpdb_3_legacy.hand_bookmarks import (
    DEFAULT_TAG_PRESETS,
    TAG_ORIGIN_PRESET,
    TAG_ORIGIN_USER,
    BookmarkError,
    HandBookmarkRepository,
    HandTag,
)
from tests.bookmark_db import open_bookmark_db, user_tags
from tests.test_hand_bookmarks import _count, _filtered_ids, _hand_ids

#: The statements these tests run themselves: a table of fixed text, so no query is
#: ever assembled from parts.
STATEMENTS = {
    "drop_tags": "DROP TABLE HandTags",
    "legacy_tags": (
        "CREATE TABLE HandTags (id INTEGER PRIMARY KEY, name VARCHAR(64) NOT NULL, "
        "nameKey VARCHAR(64) NOT NULL UNIQUE, color VARCHAR(7), description TEXT, createdTs timestamp)"
    ),
    "legacy_insert": "INSERT INTO HandTags (id, name, nameKey, color) VALUES (?, ?, ?, ?)",
    "bookmark_id": "SELECT id FROM HandBookmarks ORDER BY id",
    "link_tag": "INSERT INTO HandBookmarkTags (bookmarkId, tagId) VALUES (?, ?)",
    "link_count": "SELECT COUNT(*) FROM HandBookmarkTags",
    "delete_preset": "DELETE FROM HandTags WHERE presetKey = ?",
    "delete_all_tags": "DELETE FROM HandTags",
    "set_icon": "UPDATE HandTags SET iconKey = ? WHERE id = ?",
    "hide_tag": "UPDATE HandTags SET hidden = TRUE WHERE id = ?",
    "hand_identity": (
        "SELECT s.name, s.code, h.siteHandNo FROM Hands h INNER JOIN Gametypes g ON g.id = h.gametypeId "
        "INNER JOIN Sites s ON s.id = g.siteId ORDER BY h.id"
    ),
    "hands": "SELECT * FROM Hands ORDER BY 1",
    "hands_players": "SELECT * FROM HandsPlayers ORDER BY 1",
    "hud_cache": "SELECT * FROM HudCache ORDER BY 1",
    "column_names": "PRAGMA table_info(HandTags)",
    "table_presence": "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?",
}

#: One ALTER per catalogue column, spelled out: a database can be put back in the
#: state of one that already had the column, to show a migration pass adds only
#: the ones a table still lacks.
CATALOG_COLUMN_ADDS = {
    "origin": "ALTER TABLE HandTags ADD COLUMN origin VARCHAR(8) NOT NULL DEFAULT 'user'",
    "presetKey": "ALTER TABLE HandTags ADD COLUMN presetKey VARCHAR(48)",
    "iconKey": "ALTER TABLE HandTags ADD COLUMN iconKey VARCHAR(32)",
    "sortOrder": "ALTER TABLE HandTags ADD COLUMN sortOrder INT NOT NULL DEFAULT 0",
    "pinned": "ALTER TABLE HandTags ADD COLUMN pinned BOOLEAN NOT NULL DEFAULT FALSE",
    "hidden": "ALTER TABLE HandTags ADD COLUMN hidden BOOLEAN NOT NULL DEFAULT FALSE",
}


@pytest.fixture
def db(tmp_path: Path) -> Iterator[Database]:
    yield from open_bookmark_db(tmp_path)


@pytest.fixture
def second_db(tmp_path: Path) -> Iterator[Database]:
    """A second, freshly seeded database: the destination of a cross-database restore."""
    fresh = tmp_path / "second"
    fresh.mkdir()
    yield from open_bookmark_db(fresh)


def _run(db: Database, name: str, params: tuple = ()) -> list[tuple]:
    """Run one statement of :data:`STATEMENTS`, returning its rows."""
    cursor = db.get_cursor()
    cursor.execute(STATEMENTS[name], params)
    return [tuple(row) for row in cursor.fetchall()]


@pytest.fixture
def named_collisions() -> Iterator[None]:
    """Isolate the process-wide record of preset collisions, which outlives one database.

    The real set is put back afterwards so a test that names a collision cannot
    change what another database would have been told.
    """
    saved = set(database_migrations._reported_preset_collisions)  # noqa: SLF001
    database_migrations._reported_preset_collisions.clear()  # noqa: SLF001
    yield
    database_migrations._reported_preset_collisions.clear()  # noqa: SLF001
    database_migrations._reported_preset_collisions.update(saved)  # noqa: SLF001


def _preset(repo: HandBookmarkRepository, key: str) -> HandTag:
    """The visible tag of default preset ``key``."""
    return next(tag for tag in repo.list_tags() if tag.preset_key == key)


def _pre_catalogue_table(db: Database, *, name: str = "Mine", present: Sequence[str] = ()) -> None:
    """Put ``HandTags`` back in its pre-#1082 shape, holding one tag the person wrote.

    ``present`` names the catalogue columns the table is left with, so a test can
    stand a database up in the state of one that had already gained some of them:
    the migration pass then has to add only the rest.
    """
    display, key = normalize_tag_name(name)
    cursor = db.get_cursor()
    cursor.execute(STATEMENTS["drop_tags"])
    cursor.execute(STATEMENTS["legacy_tags"])
    for column in present:
        cursor.execute(CATALOG_COLUMN_ADDS[column])
    cursor.execute(STATEMENTS["legacy_insert"], (3, display, key, "#123456"))
    db.commit()


# -- a fresh database, and one that predates the catalogue ----------------


def test_a_new_database_is_born_with_the_default_catalogue(db: Database) -> None:
    tags = HandBookmarkRepository(db).list_tags()

    assert [tag.preset_key for tag in tags] == [preset.key for preset in DEFAULT_TAG_PRESETS]
    assert [tag.name for tag in tags] == [preset.name for preset in DEFAULT_TAG_PRESETS]
    assert [tag.icon_key for tag in tags] == [preset.icon_key for preset in DEFAULT_TAG_PRESETS]
    assert [tag.color for tag in tags] == [preset.color for preset in DEFAULT_TAG_PRESETS]
    assert [tag.sort_order for tag in tags] == [preset.sort_order for preset in DEFAULT_TAG_PRESETS]
    assert all(tag.origin == TAG_ORIGIN_PRESET and tag.is_preset for tag in tags)
    assert not any(tag.pinned or tag.hidden for tag in tags)
    assert all(tag.icon in TAG_ICON_KEYS for tag in tags)
    assert user_tags(HandBookmarkRepository(db)) == []


def test_offering_the_catalogue_again_changes_nothing_at_all(db: Database) -> None:
    repo = HandBookmarkRepository(db)
    before = repo.list_tags()

    result = repo.ensure_default_tag_presets()
    db.ensure_feature_tables()
    db.ensure_feature_tables()

    assert not result.created and not result.collisions
    assert set(result.present) == {preset.key for preset in DEFAULT_TAG_PRESETS}
    assert repo.list_tags() == before
    assert _count(db, "HandTags") == len(DEFAULT_TAG_PRESETS)


def test_an_older_database_keeps_its_tags_and_gains_only_the_free_presets(db: Database) -> None:
    hand_id = _hand_ids(db)[0]
    repo = HandBookmarkRepository(db)
    repo.mark(hand_id)
    bookmark_id = int(_run(db, "bookmark_id")[0][0])
    # An older database: the pre-catalogue table, one tag the person wrote, one link.
    cursor = db.get_cursor()
    cursor.execute(STATEMENTS["drop_tags"])
    cursor.execute(STATEMENTS["legacy_tags"])
    cursor.execute(STATEMENTS["legacy_insert"], (3, "Bluff", "bluff", "#123456"))
    cursor.execute(STATEMENTS["link_tag"], (bookmark_id, 3))
    db.commit()

    db.ensure_feature_tables()

    tags = {tag.id: tag for tag in repo.list_tags(include_hidden=True)}
    assert tags[3].name == "Bluff" and tags[3].color == "#123456"
    assert tags[3].origin == TAG_ORIGIN_USER
    assert tags[3].preset_key is None and tags[3].icon_key is None
    assert tags[3].icon == TAG_ICON_GENERIC, "a tag with no icon of its own gets the generic one"
    assert tags[3].sort_order == 0 and not tags[3].pinned and not tags[3].hidden
    # The person's tag holds the name the catalogue would have used, so that one
    # preset is not created at all; the other five are.
    assert "bluff" not in {tag.preset_key for tag in tags.values()}
    assert {tag.preset_key for tag in tags.values() if tag.preset_key} == {
        preset.key for preset in DEFAULT_TAG_PRESETS if preset.key != "bluff"
    }
    bookmark = repo.get(hand_id)
    assert bookmark is not None and bookmark.tags == ("Bluff",), "the assignment survived the migration"
    assert _count(db, "HandTags") == len(DEFAULT_TAG_PRESETS)


def test_the_catalogue_columns_are_added_without_touching_a_single_row(db: Database) -> None:
    repo = HandBookmarkRepository(db)
    repo.create_tag("Mine", color="#123456", description="kept")
    tag_id = user_tags(repo)[0].id

    db._ensure_handtags_catalog_columns()  # noqa: SLF001  # a second pass changes nothing
    db._ensure_handtags_catalog_columns()  # noqa: SLF001

    mine = repo.tag_by_id(tag_id)
    assert mine is not None and (mine.name, mine.color, mine.description) == ("Mine", "#123456", "kept")
    assert _count(db, "HandTags") == len(DEFAULT_TAG_PRESETS) + 1


@pytest.mark.parametrize("already_present", sorted(CATALOG_COLUMN_ADDS))
def test_a_table_that_already_has_one_catalogue_column_gains_only_the_others(
    db: Database, already_present: str
) -> None:
    """A database half migrated by an interrupted pass is finished, not rebuilt."""
    _pre_catalogue_table(db, present=[already_present])

    db._ensure_handtags_catalog_columns()  # noqa: SLF001

    columns = {str(row[1]) for row in _run(db, "column_names")}
    assert set(HANDTAGS_CATALOG_COLUMNS) <= columns
    mine = HandBookmarkRepository(db).tag_by_id(3)
    assert mine is not None and (mine.name, mine.color, mine.description) == ("Mine", "#123456", None)
    assert _count(db, "HandTags") == 1, "the person's tag survived the ALTERs"


def test_a_pre_catalogue_table_gains_every_catalogue_column_at_once(db: Database) -> None:
    _pre_catalogue_table(db)

    db._ensure_handtags_catalog_columns()  # noqa: SLF001

    columns = {str(row[1]) for row in _run(db, "column_names")}
    assert set(HANDTAGS_CATALOG_COLUMNS) <= columns
    mine = HandBookmarkRepository(db).tag_by_id(3)
    assert mine is not None and mine.origin == TAG_ORIGIN_USER
    assert mine.preset_key is None and mine.sort_order == 0 and not mine.pinned and not mine.hidden


def test_a_second_pass_over_a_migrated_catalogue_adds_no_column_and_no_preset(db: Database) -> None:
    repo = HandBookmarkRepository(db)
    db.ensure_feature_tables()
    columns = {str(row[1]) for row in _run(db, "column_names")}
    tags = repo.list_tags()

    db.ensure_feature_tables()

    assert {str(row[1]) for row in _run(db, "column_names")} == columns
    assert repo.list_tags() == tags
    assert _count(db, "HandTags") == len(DEFAULT_TAG_PRESETS), "a second pass offers nothing twice"


def test_the_default_catalogue_is_offered_again_to_a_database_that_lost_it(
    db: Database, caplog: pytest.LogCaptureFixture
) -> None:
    repo = HandBookmarkRepository(db)
    for preset in DEFAULT_TAG_PRESETS:
        _run(db, "delete_preset", (preset.key,))
    db.commit()

    with caplog.at_level(logging.INFO, logger=database_migrations.log.logger.name):
        db.ensure_hand_tag_presets()

    assert {tag.preset_key for tag in repo.list_tags()} == {preset.key for preset in DEFAULT_TAG_PRESETS}
    offered = [record.getMessage() for record in caplog.records if "Offered" in record.getMessage()]
    assert offered == [
        f"Offered {len(DEFAULT_TAG_PRESETS)} default hand tags: " + ", ".join(p.key for p in DEFAULT_TAG_PRESETS)
    ]


@pytest.mark.usefixtures("named_collisions")
def test_a_collision_is_named_once_in_the_life_of_the_process(
    db: Database, caplog: pytest.LogCaptureFixture
) -> None:
    """The catalogue pass runs on every connection; the explanation is said once."""
    _pre_catalogue_table(db, name="Bluff")

    with caplog.at_level(logging.INFO, logger=database_migrations.log.logger.name):
        db.ensure_feature_tables()
        first = [record for record in caplog.records if "was not created" in record.getMessage()]
        db.ensure_hand_tag_presets()
        second = [record for record in caplog.records if "was not created" in record.getMessage()]

    assert len(first) == 1
    assert "Bluff" in first[0].getMessage(), "the person's own tag is named, not the preset's key"
    assert second == first, "the same database does not repeat the collision on the next connection"
    tags = HandBookmarkRepository(db).list_tags()
    assert "bluff" not in {tag.preset_key for tag in tags}, "the name stayed with the person's tag"
    assert [tag.name for tag in user_tags(HandBookmarkRepository(db))] == ["Bluff"]


def test_a_catalogue_nobody_can_read_does_not_stop_the_connection(
    db: Database, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    before = HandBookmarkRepository(db).list_tags()

    def failing(_self: HandBookmarkRepository) -> None:
        raise RuntimeError("catalogue unreadable")

    monkeypatch.setattr(HandBookmarkRepository, "ensure_default_tag_presets", failing)
    with caplog.at_level(logging.WARNING, logger=database_migrations.log.logger.name):
        db.ensure_hand_tag_presets()
    monkeypatch.undo()

    assert any("Could not offer the default hand tags" in record.getMessage() for record in caplog.records)
    assert HandBookmarkRepository(db).list_tags() == before, "the connection is rolled back, not poisoned"


def test_a_tag_table_that_cannot_be_rebuilt_is_reported_and_left_as_it_was(
    db: Database, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _pre_catalogue_table(db)
    monkeypatch.setitem(db.sql.query, "createHandTagsTable", "CREATE TABLE oops (")
    with caplog.at_level(logging.ERROR, logger=database_migrations.log.logger.name):
        db._ensure_handtags_never_reuse_ids()  # noqa: SLF001
    monkeypatch.undo()

    assert any("Could not make HandTags ids permanent" in record.getMessage() for record in caplog.records)
    assert _count(db, "HandTags") == 1, "the rollback put the table back with its tag"
    assert _run(db, "table_presence", ("HandTags_old",)) == [], "the half-renamed table is not left behind"


# -- what happens to a preset the person edited or removed ----------------


def test_a_renamed_and_recoloured_preset_is_never_overwritten(db: Database) -> None:
    repo = HandBookmarkRepository(db)
    repo.rename_tag("Mistake", "Erreur")
    repo.set_tag_metadata("Erreur", color="#000000", icon_key="book-open")

    result = repo.ensure_default_tag_presets()

    assert not result.created and not result.collisions
    mistake = _preset(repo, "mistake")
    assert (mistake.name, mistake.color, mistake.icon_key) == ("Erreur", "#000000", "book-open")


def test_a_removed_preset_is_hidden_and_never_resurrected(db: Database) -> None:
    hand_id = _hand_ids(db)[0]
    repo = HandBookmarkRepository(db)
    repo.mark(hand_id)
    repo.assign_tag(hand_id, "Study")
    study = _preset(repo, "study")

    assert repo.delete_tag("Study") is True

    assert [tag.preset_key for tag in repo.list_tags()] == [
        preset.key for preset in DEFAULT_TAG_PRESETS if preset.key != "study"
    ]
    assert repo.delete_tag("Study") is False, "an already removed preset is not removed twice"
    assert _run(db, "link_count") == [(0,)], "the assignments go with it"
    bookmark = repo.get(hand_id)
    assert bookmark is not None and not bookmark.tags, "the favorite and its note stay"
    hidden = repo.tag_by_id(study.id)
    assert hidden is not None and hidden.hidden and hidden.preset_key == "study"

    # Every later connection offers the catalogue again, and must not bring it back.
    assert not repo.ensure_default_tag_presets().created
    db.ensure_feature_tables()
    kept = repo.tag_by_id(study.id)
    assert kept is not None and kept.hidden
    assert "Study" not in [tag.name for tag in repo.list_tags()]
    # Its name stays reserved: no new tag can quietly take it.
    with pytest.raises(BookmarkError):
        repo.create_tag("study")


def test_resetting_the_catalogue_restores_only_what_is_missing(db: Database) -> None:
    repo = HandBookmarkRepository(db)
    repo.delete_tag("Study")
    repo.rename_tag("Mistake", "Erreur")
    _run(db, "delete_preset", ("bluff",))
    db.commit()

    reset = repo.reset_tag_presets()

    assert reset.restored == ("study",)
    assert reset.created == ("bluff",)
    assert not reset.collisions
    assert _preset(repo, "study").hidden is False
    assert _preset(repo, "mistake").name == "Erreur", "a rename is the person's, not the reset's"
    assert len(repo.list_tags()) == len(DEFAULT_TAG_PRESETS)


def test_a_user_tag_holding_a_default_name_is_reported_and_kept(db: Database) -> None:
    repo = HandBookmarkRepository(db)
    for preset in DEFAULT_TAG_PRESETS:
        _run(db, "delete_preset", (preset.key,))
    db.commit()
    mine = repo.create_tag("Study", color="#123456", description="mine, not the catalogue's")

    result = repo.ensure_default_tag_presets()

    assert ("study", "Study") in {(collision.preset_key, collision.tag.name) for collision in result.collisions}
    assert "study" not in {tag.preset_key for tag in repo.list_tags()}
    kept = repo.tag_by_id(mine.id)
    assert kept is not None
    assert (kept.origin, kept.color, kept.description) == (TAG_ORIGIN_USER, "#123456", "mine, not the catalogue's")


def test_adopting_a_collision_keeps_the_name_and_colour_of_the_persons_tag(db: Database) -> None:
    repo = HandBookmarkRepository(db)
    hand_id = _hand_ids(db)[0]
    repo.mark(hand_id)
    for preset in DEFAULT_TAG_PRESETS:
        _run(db, "delete_preset", (preset.key,))
    db.commit()
    mine = repo.create_tag("Study", color="#123456", description="mine")
    repo.assign_tag(hand_id, "Study")

    adopted = repo.adopt_preset("study", "Study")

    assert adopted.id == mine.id, "adoption recognises the tag, it does not move it"
    assert adopted.is_preset and adopted.preset_key == "study"
    assert (adopted.name, adopted.color, adopted.description) == ("Study", "#123456", "mine")
    assert adopted.icon_key == "book-open" and adopted.sort_order == 40
    bookmark = repo.get(hand_id)
    assert bookmark is not None and bookmark.tags == ("Study",)
    later = repo.ensure_default_tag_presets()
    assert "study" not in later.created, "an adopted preset is in the catalogue, not created again"
    assert len(later.created) == len(DEFAULT_TAG_PRESETS) - 1
    with pytest.raises(BookmarkError):
        repo.adopt_preset("study", "Study")
    with pytest.raises(BookmarkError):
        repo.adopt_preset("not-a-preset", "Study")


def test_renaming_the_persons_tag_lets_the_default_one_be_created(db: Database) -> None:
    repo = HandBookmarkRepository(db)
    for preset in DEFAULT_TAG_PRESETS:
        _run(db, "delete_preset", (preset.key,))
    db.commit()
    mine = repo.create_tag("Study", color="#123456")

    repo.rename_tag("Study", "My study")

    result = repo.ensure_default_tag_presets()
    assert "study" in result.created
    assert _preset(repo, "study").name == "Study"
    kept = repo.tag_by_id(mine.id)
    assert kept is not None and (kept.name, kept.color) == ("My study", "#123456")


# -- editing a tag, ordering it, assigning it -----------------------------


def test_editing_visual_metadata_keeps_the_id_the_assignments_and_the_saved_filter(db: Database) -> None:
    hand_id = _hand_ids(db)[0]
    repo = HandBookmarkRepository(db)
    repo.mark(hand_id)
    repo.assign_tag(hand_id, "Study")
    study = _preset(repo, "study")
    assert _filtered_ids(db, marked="marked", tag_ids=[study.id]) == [hand_id]

    edited = repo.set_tag_metadata(
        "Study", color="#00FF00", description="evening sessions", icon_key="lightning", pinned=True
    )

    assert edited.id == study.id
    assert (edited.color, edited.description, edited.icon_key, edited.pinned) == (
        "#00FF00",
        "evening sessions",
        "lightning",
        True,
    )
    assert edited.name == "Study", "editing the look never renames the tag"
    bookmark = repo.get(hand_id)
    assert bookmark is not None and bookmark.tags == ("Study",)
    assert _filtered_ids(db, marked="marked", tag_ids=[study.id]) == [hand_id], "the saved filter still names it"
    assert missing_tag_ids(repo, [study.id]) == []


def test_metadata_edits_leave_the_fields_they_do_not_name_alone(db: Database) -> None:
    repo = HandBookmarkRepository(db)
    repo.create_tag("Probe", color="#111111", description="d", icon_key="warning")

    repo.set_tag_metadata("Probe", pinned=True)
    probe = user_tags(repo)[0]
    assert (probe.color, probe.description, probe.icon_key, probe.pinned) == ("#111111", "d", "warning", True)

    repo.set_tag_metadata("Probe", color=None, description=None, icon_key=None, pinned=False)
    probe = user_tags(repo)[0]
    assert (probe.color, probe.description, probe.icon_key, probe.pinned) == (None, None, None, False)
    assert probe.icon == TAG_ICON_GENERIC


def test_the_catalogue_order_is_explicit_and_stable(db: Database) -> None:
    repo = HandBookmarkRepository(db)
    zulu = repo.create_tag("zulu")
    alpha = repo.create_tag("alpha")
    assert [tag.name for tag in repo.list_tags()][:2] == ["alpha", "zulu"], "name order before any reorder"

    repo.reorder_tags([zulu.id, alpha.id])

    names = [tag.name for tag in repo.list_tags()]
    assert names[:2] == ["zulu", "alpha"]
    assert names[2:] == [preset.name for preset in DEFAULT_TAG_PRESETS], "the rest keeps its order"
    positions = [tag.sort_order for tag in repo.list_tags()]
    assert positions == sorted(positions)
    assert repo.reorder_tags([]) == repo.list_tags(), "an empty reorder moves nothing"
    with pytest.raises(BookmarkError):
        repo.reorder_tags([alpha.id, alpha.id])
    with pytest.raises(BookmarkError):
        repo.reorder_tags([999])


def test_a_reorder_writes_only_the_rows_that_move(db: Database) -> None:
    repo = HandBookmarkRepository(db)
    zulu = repo.create_tag("zulu")
    repo.reorder_tags([zulu.id])
    before = {tag.id: tag.sort_order for tag in repo.list_tags(include_hidden=True)}

    repo.reorder_tags([zulu.id])

    assert {tag.id: tag.sort_order for tag in repo.list_tags(include_hidden=True)} == before


def test_icon_keys_are_bounded_and_an_unknown_one_falls_back(db: Database) -> None:
    repo = HandBookmarkRepository(db)
    plain = repo.create_tag("plain")
    assert plain.icon_key is None and plain.icon == TAG_ICON_GENERIC
    with pytest.raises(BookmarkError):
        repo.create_tag("rocket", icon_key="rocket")
    with pytest.raises(BookmarkError):
        repo.set_tag_metadata("plain", icon_key="rocket")
    with pytest.raises(BookmarkError):
        repo.set_tag_metadata("plain", icon_key=7)  # type: ignore[arg-type]
    assert repo.set_tag_metadata("plain", icon_key="  ").icon_key is None, "blank means the generic icon"

    # A row written by another tool may hold a key this build does not know.
    _run(db, "set_icon", ("rocket", plain.id))
    db.commit()
    unknown = repo.tag_by_id(plain.id)
    assert unknown is not None and unknown.icon_key == "rocket"
    assert unknown.icon == TAG_ICON_GENERIC, "an unknown key draws the generic icon, not nothing"


def test_a_colour_that_is_not_hexadecimal_is_refused(db: Database) -> None:
    repo = HandBookmarkRepository(db)
    for index, bad in enumerate(("#zzzzzz", "#1234567", "#12345", "123456", "red", "", "#12345g", 7)):
        with pytest.raises(BookmarkError):
            repo.create_tag(f"colour {index}", color=bad)  # type: ignore[arg-type]
    repo.create_tag("ok")
    for bad in ("#zzzzzz", "#1234567", "red"):
        with pytest.raises(BookmarkError):
            repo.set_tag_metadata("ok", color=bad)
    assert [tag.name for tag in user_tags(repo)] == ["ok"]
    assert repo.set_tag_metadata("ok", color="#0aB1c2").color == "#0aB1c2"


def test_a_failed_catalogue_write_changes_nothing(db: Database, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = HandBookmarkRepository(db)
    zulu = repo.create_tag("zulu")
    repo.create_tag("alpha")
    before = repo.list_tags()
    real_run = repo._run

    def failing(statement: str, params: tuple = ()):
        if statement in {"tag_set_sort_order", "tag_set_metadata"}:
            raise RuntimeError("write failure")
        return real_run(statement, params)

    monkeypatch.setattr(repo, "_run", failing)
    with pytest.raises(RuntimeError, match="write failure"):
        repo.reorder_tags([zulu.id])
    with pytest.raises(RuntimeError, match="write failure"):
        repo.set_tag_metadata("alpha", pinned=True)
    monkeypatch.undo()

    assert repo.list_tags() == before
    assert not any(tag.pinned for tag in repo.list_tags())


def test_a_failed_seed_leaves_the_catalogue_as_it_was(db: Database, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = HandBookmarkRepository(db)
    for preset in DEFAULT_TAG_PRESETS:
        _run(db, "delete_preset", (preset.key,))
    db.commit()
    real_run = repo._run

    def failing(statement: str, params: tuple = ()):
        if statement == "tag_insert":
            raise RuntimeError("write failure")
        return real_run(statement, params)

    monkeypatch.setattr(repo, "_run", failing)
    with pytest.raises(RuntimeError, match="write failure"):
        repo.ensure_default_tag_presets()
    monkeypatch.undo()

    assert repo.list_tags() == []


def test_assigning_several_tags_by_id_or_by_name_keeps_both_in_step(db: Database) -> None:
    ids = _hand_ids(db)
    repo = HandBookmarkRepository(db)
    for hand_id in ids[:2]:
        repo.mark(hand_id)
    study, bluff = _preset(repo, "study"), _preset(repo, "bluff")
    assert _count(db, "HandBookmarkTags") == 0

    repo.set_tag_ids(ids[0], [study.id, bluff.id])
    repo.set_tag_ids(ids[1], [bluff.id])

    first = repo.get(ids[0])
    second = repo.get(ids[1])
    assert first is not None and first.tags == ("Bluff", "Study")
    assert second is not None and second.tags == ("Bluff",)
    repo.set_tags(ids[0], ["Bluff"])
    first = repo.get(ids[0])
    assert first is not None and first.tags == ("Bluff",)
    with pytest.raises(BookmarkError):
        repo.set_tag_ids(ids[0], [999])
    with pytest.raises(BookmarkError):
        repo.set_tag_ids(ids[0], [True])  # type: ignore[list-item]
    first = repo.get(ids[0])
    assert first is not None and first.tags == ("Bluff",), "a refused selection changes nothing"


def test_any_and_all_select_exactly_the_tagged_hands(db: Database) -> None:
    ids = _hand_ids(db)
    repo = HandBookmarkRepository(db)
    for hand_id in ids[:3]:
        repo.mark(hand_id)
    study, bluff = _preset(repo, "study"), _preset(repo, "bluff")
    repo.set_tag_ids(ids[0], [study.id, bluff.id])
    repo.set_tag_ids(ids[1], [study.id])

    both = [study.id, bluff.id]
    assert _filtered_ids(db, marked="marked", tag_mode="any", tag_ids=both) == [ids[0], ids[1]]
    assert _filtered_ids(db, marked="marked", tag_mode="all", tag_ids=both) == [ids[0]]
    assert _filtered_ids(db, marked="marked", tag_ids=[bluff.id]) == [ids[0]]


def test_a_removed_preset_id_is_kept_for_the_saved_filters_that_name_it(db: Database) -> None:
    hand_id = _hand_ids(db)[0]
    repo = HandBookmarkRepository(db)
    repo.mark(hand_id)
    repo.assign_tag(hand_id, "Bluff")
    bluff = _preset(repo, "bluff")

    repo.delete_tag("Bluff")

    assert missing_tag_ids(repo, [bluff.id]) == [], "the id still names the removed preset, it is not recycled"
    assert _filtered_ids(db, marked="marked", tag_ids=[bluff.id]) == [], "and it selects nothing any more"


# -- reading a page of annotations ----------------------------------------


def test_tags_of_a_page_are_read_in_bounded_batches_and_never_per_row(
    db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    ids = _hand_ids(db)[:5]
    repo = HandBookmarkRepository(db)
    for hand_id in ids[:3]:
        repo.mark(hand_id)
    repo.assign_tag(ids[0], "Study")
    repo.assign_tag(ids[0], "Bluff")
    expected = ("Study", "Bluff")
    seen: list[str] = []
    real_run = repo._run

    def counting(statement: str, params: tuple = ()):
        seen.append(statement)
        return real_run(statement, params)

    monkeypatch.setattr(repo, "_run", counting)
    found = repo.tags_for_hand_ids(ids, batch=2)
    monkeypatch.undo()

    assert tuple(tag.name for tag in found[ids[0]]) == expected, "catalogue order, not assignment order"
    assert not found[ids[1]] and not found[ids[2]]
    assert ids[3] not in found and ids[4] not in found, "a hand that is not a favorite has no entry"
    assert set(seen) == {"bookmark_ids_for_hands", "tag_rows_of_bookmark_range"}
    assert len(seen) <= 2 * 3, "two statements per batch of two ids, whatever the page holds"
    assert repo.tags_for_hand_ids([]) == {}
    with pytest.raises(BookmarkError):
        repo.tags_for_hand_ids(ids, batch=0)
    with pytest.raises(BookmarkError):
        repo.tags_for_hand_ids([0])


def test_tag_metadata_reads_leave_the_hands_statistics_and_hud_cache_alone(db: Database) -> None:
    hand_id = _hand_ids(db)[0]
    repo = HandBookmarkRepository(db)
    repo.mark(hand_id)
    repo.assign_tag(hand_id, "Study")

    def snapshot() -> dict[str, list[tuple]]:
        return {name: _run(db, name) for name in ("hands", "hands_players", "hud_cache")}

    before = snapshot()
    repo.set_tag_metadata("Study", color="#010203", icon_key="warning", pinned=True)
    repo.reorder_tags([_preset(repo, "study").id])
    repo.ensure_default_tag_presets()
    repo.tags_for_hand_ids([hand_id])
    repo.export_archive()

    assert snapshot() == before, "tagging changed a hand, a statistic or a HUD cache row"


# -- archives --------------------------------------------------------------


def test_an_archive_carries_the_catalogue_metadata_and_restores_it(db: Database) -> None:
    repo = HandBookmarkRepository(db)
    probe = repo.create_tag("Probe", color="#abcdef", description="archive me", icon_key="warning")
    repo.set_tag_metadata("Probe", pinned=True)
    repo.reorder_tags([probe.id])
    archive = repo.export_archive()

    assert archive["version"] == 2
    definition = next(entry for entry in archive["tags"] if entry["name"] == "Probe")
    assert (definition["icon_key"], definition["origin"], definition["pinned"]) == ("warning", TAG_ORIGIN_USER, True)
    assert definition["sort_order"] > 0
    preset_definition = next(entry for entry in archive["tags"] if entry["name"] == "Study")
    assert (preset_definition["preset_key"], preset_definition["origin"]) == ("study", TAG_ORIGIN_PRESET)

    _run(db, "delete_all_tags")
    db.commit()
    restored = repo.restore_archive(archive)

    assert restored.imported == 0 and not restored.unresolved and not restored.conflicts
    back = next(tag for tag in repo.list_tags() if tag.name == "Probe")
    assert (back.color, back.description, back.icon_key, back.pinned) == ("#abcdef", "archive me", "warning", True)
    assert {tag.preset_key for tag in repo.list_tags() if tag.is_preset} == {
        preset.key for preset in DEFAULT_TAG_PRESETS
    }


def test_a_layout_1_archive_is_imported_as_the_persons_own_tags(db: Database) -> None:
    hand = _run(db, "hand_identity")[0]
    archive = {
        "format": BOOKMARK_ARCHIVE_FORMAT,
        "version": 1,
        "scope": "fpdb-database",
        "exported_at": "2025-01-01T00:00:00Z",
        "tags": [{"name": "Legacy", "color": "#112233", "description": "written before the catalogue"}],
        "bookmarks": [
            {
                "hand": {
                    "site_name": hand[0],
                    "site_code": hand[1],
                    "source_site_id": "1",
                    "site_hand_no": str(hand[2]),
                },
                "note": "from layout 1",
                "review_status": hb.REVIEW_REVIEWED,
                "source": hb.SOURCE_MANUAL,
                "tags": ["Legacy"],
            }
        ],
    }
    repo = HandBookmarkRepository(db)

    result = repo.restore_archive(archive)

    assert (result.imported, result.unchanged) == (1, 0)
    assert not result.unresolved and not result.conflicts
    legacy = user_tags(repo)
    assert [tag.name for tag in legacy] == ["Legacy"]
    assert legacy[0].origin == TAG_ORIGIN_USER and legacy[0].preset_key is None
    assert legacy[0].color == "#112233" and legacy[0].icon == TAG_ICON_GENERIC
    hand_id = _hand_ids(db)[0]
    bookmark = repo.get(hand_id)
    assert bookmark is not None and bookmark.tags == ("Legacy",)


def test_a_layout_1_archive_never_takes_a_preset_identity_it_does_not_have(db: Database) -> None:
    repo = HandBookmarkRepository(db)
    archive = repo.export_archive()
    archive["version"] = 1
    for definition in archive["tags"]:
        for field in ("preset_key", "icon_key", "origin", "sort_order", "pinned"):
            definition.pop(field, None)
    _run(db, "delete_all_tags")
    db.commit()

    restored = repo.restore_archive(archive)

    assert not restored.conflicts
    assert all(tag.origin == TAG_ORIGIN_USER and tag.preset_key is None for tag in repo.list_tags())
    assert sorted(tag.name for tag in repo.list_tags()) == sorted(preset.name for preset in DEFAULT_TAG_PRESETS)


def test_a_legacy_tag_named_like_a_seeded_preset_keeps_its_annotation(db: Database) -> None:
    """A database born with the catalogue must not swallow a layout 1 tag and its bookmark.

    The archive knows nothing of presets: its ``Bluff`` is a tag its author wrote.
    This database's ``Bluff`` is the one the catalogue offered, with its own colour
    and icon, so the two are not the same tag -- but the name is taken, and the
    annotation is what must survive. Refusing it would restore zero annotations into
    a database that holds none.
    """
    hand = _run(db, "hand_identity")[0]
    repo = HandBookmarkRepository(db)
    preset = _preset(repo, "bluff")
    archive = {
        "format": BOOKMARK_ARCHIVE_FORMAT,
        "version": 1,
        "scope": "fpdb-database",
        "exported_at": "2025-01-01T00:00:00Z",
        "tags": [{"name": "Bluff"}],
        "bookmarks": [
            {
                "hand": {
                    "site_name": hand[0],
                    "site_code": hand[1],
                    "source_site_id": "1",
                    "site_hand_no": str(hand[2]),
                },
                "note": "written before the catalogue",
                "review_status": hb.REVIEW_REVIEWED,
                "source": hb.SOURCE_MANUAL,
                "tags": ["Bluff"],
            }
        ],
    }

    result = repo.restore_archive(archive)

    assert (result.imported, result.unchanged) == (1, 0)
    bookmark = repo.get(_hand_ids(db)[0])
    assert bookmark is not None
    assert bookmark.note == "written before the catalogue" and bookmark.tags == ("Bluff",)
    kept = _preset(repo, "bluff")
    assert (kept.color, kept.icon_key) == (preset.color, preset.icon_key), "the catalogue's look is not overwritten"
    assert [conflict["kind"] for conflict in result.conflicts] == ["tag-metadata"], (
        "the metadata that was not applied is still reported"
    )


def test_two_archived_tags_that_land_on_one_local_tag_are_reported_not_raised(
    db: Database, second_db: Database
) -> None:
    """Two tags the archive holds apart must not become two links to one row.

    The source renamed its ``Study`` preset to ``Studying`` and wrote a tag of its
    own called ``Study`` beside it. A database that still calls its preset ``Study``
    resolves both definitions to that one row: inserting a link for each would break
    the link's uniqueness and roll the whole restore back, unrelated annotations
    included.
    """
    repo = HandBookmarkRepository(db)
    tagged_twice, tagged_once = _hand_ids(db)[:2]
    study = _preset(repo, "study")
    repo.rename_tag("Study", "Studying")
    beside = repo.create_tag("Study", color=study.color, icon_key=study.icon_key)
    repo.mark(tagged_twice)
    repo.mark(tagged_once)
    repo.set_tag_ids(tagged_twice, [study.id, beside.id])
    repo.set_tag_ids(tagged_once, [study.id])
    archive = repo.export_archive()

    restored = HandBookmarkRepository(second_db).restore_archive(archive)

    collisions = [conflict for conflict in restored.conflicts if conflict["kind"] == "tag-collision"]
    assert len(collisions) == 1
    assert sorted(collisions[0]["tags"]) == ["Study", "Studying"]
    reported = [conflict for conflict in restored.conflicts if conflict["kind"] == "bookmark"]
    assert len(reported) == 1, "the annotation carrying both is reported instead of linked twice"
    assert restored.imported == 1, "the annotation naming one tag is restored"
    destination = HandBookmarkRepository(second_db)
    once = destination.get(tagged_once)
    assert once is not None and once.tags == ("Study",)
    assert _count(second_db, "HandBookmarkTags") == 1, "no link was written twice"


def test_restoring_a_catalogue_into_another_language_finds_the_presets_by_key(db: Database) -> None:
    repo = HandBookmarkRepository(db)
    archive = repo.export_archive()
    before = {tag.preset_key: tag.id for tag in repo.list_tags()}
    repo.rename_tag("Mistake", "Erreur")
    repo.rename_tag("Well played", "Bien joué")

    result = repo.restore_archive(archive)

    assert not result.conflicts, "the same presets under other names are not a conflict"
    assert {tag.preset_key: tag.id for tag in repo.list_tags()} == before
    assert "Mistake" not in [tag.name for tag in repo.list_tags()]
    assert _preset(repo, "mistake").name == "Erreur"


def test_a_renamed_preset_leaves_an_existing_annotation_unchanged(db: Database) -> None:
    hand_id = _hand_ids(db)[0]
    repo = HandBookmarkRepository(db)
    repo.mark(hand_id)
    repo.assign_tag(hand_id, "Study")
    archive = repo.export_archive()
    repo.rename_tag("Study", "Étudier")

    result = repo.restore_archive(archive)

    assert (result.imported, result.unchanged) == (0, 1)
    assert not result.conflicts, "the same tag under another name is not a conflict"
    bookmark = repo.get(hand_id)
    assert bookmark is not None and bookmark.tags == ("Étudier",)


def test_an_archive_carrying_an_assignment_of_a_hidden_tag_is_still_readable(db: Database) -> None:
    hand_id = _hand_ids(db)[0]
    repo = HandBookmarkRepository(db)
    repo.mark(hand_id)
    repo.assign_tag(hand_id, "Study")
    study = _preset(repo, "study")
    # The state the invariant forbids, written by a build that hid a preset without
    # taking its assignments: the archive must still describe it rather than
    # refusing to be read back later.
    _run(db, "hide_tag", (study.id,))
    db.commit()

    archive = repo.export_archive()

    definition = next(entry for entry in archive["tags"] if entry["name"] == "Study")
    assert definition["hidden"] is True
    assert definition["preset_key"] == "study"
    repo.unmark(hand_id)
    _run(db, "delete_all_tags")
    db.commit()

    restored = repo.restore_archive(archive)

    assert restored.imported == 0 and not restored.unresolved
    assert [conflict["kind"] for conflict in restored.conflicts] == ["bookmark"]
    assert restored.conflicts[0]["reason"] == "tag removed in this database; the record was kept: Study"
    assert "Study" not in [tag.name for tag in repo.list_tags()], "the removed preset is not offered again"
    assert _preset(repo, "bluff").hidden is False, "the presets that were not hidden come back"


def test_restoring_never_hands_an_annotation_back_to_a_removed_preset(db: Database) -> None:
    hand_id = _hand_ids(db)[0]
    repo = HandBookmarkRepository(db)
    repo.mark(hand_id)
    repo.assign_tag(hand_id, "Study")
    archive = repo.export_archive()
    repo.unmark(hand_id)

    assert repo.delete_tag("Study") is True
    result = repo.restore_archive(archive)

    assert result.imported == 0
    assert [conflict["reason"] for conflict in result.conflicts] == [
        "tag removed in this database; the record was kept: Study"
    ]
    assert _run(db, "link_count") == [(0,)], "no assignment was given to the hidden preset"
    assert "Study" not in [tag.name for tag in repo.list_tags()]


def test_removing_a_tag_takes_its_assignments_with_it(db: Database) -> None:
    hand_id = _hand_ids(db)[0]
    repo = HandBookmarkRepository(db)
    repo.mark(hand_id)
    repo.create_tag("Mine")
    repo.assign_tag(hand_id, "Mine")

    repo.set_tag_metadata("Mine", hidden=True)

    assert _run(db, "link_count") == [(0,)]
    bookmark = repo.get(hand_id)
    assert bookmark is not None and not bookmark.tags, "the favorite stays, its tag does not"


def test_restoring_other_metadata_reports_a_conflict_and_never_overwrites(db: Database) -> None:
    repo = HandBookmarkRepository(db)
    archive = repo.export_archive()
    repo.set_tag_metadata("Study", color="#000000", icon_key="warning")

    result = repo.restore_archive(archive)

    assert [conflict["kind"] for conflict in result.conflicts] == ["tag-metadata"]
    assert result.conflicts[0]["tag"] == "Study"
    study = _preset(repo, "study")
    assert (study.color, study.icon_key) == ("#000000", "warning"), "the local choice is kept"


def test_a_failed_archive_restore_leaves_the_catalogue_as_it_was(db: Database, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = HandBookmarkRepository(db)
    hand_id = _hand_ids(db)[0]
    repo.mark(hand_id)
    repo.assign_tag(hand_id, "Study")
    archive = repo.export_archive()
    repo.unmark(hand_id)
    _run(db, "delete_all_tags")
    db.commit()
    real_run = repo._run

    def failing(statement: str, params: tuple = ()):
        if statement == "tag_link_insert":
            raise RuntimeError("write failure")
        return real_run(statement, params)

    monkeypatch.setattr(repo, "_run", failing)
    with pytest.raises(RuntimeError, match="write failure"):
        repo.restore_archive(archive)
    monkeypatch.undo()

    assert repo.list_tags() == [], "the tags the restore created were rolled back with it"


def test_a_database_backup_carries_the_catalogue_metadata(db: Database, tmp_path: Path) -> None:
    hand_id = _hand_ids(db)[0]
    repo = HandBookmarkRepository(db)
    repo.mark(hand_id)
    repo.assign_tag(hand_id, "Study")
    repo.set_tag_metadata("Study", color="#010203", icon_key="warning", pinned=True)
    config = db.test_config  # type: ignore[attr-defined]
    db.close_connection()
    path = Path(config.get_db_parameters()["db-databaseName"])

    backup = backup_database(path, tmp_path / "backups")
    assert backup.integrity == "ok"
    assert restore_backup(backup.path, path) is not None

    restored_db = Database(config)
    try:
        again = HandBookmarkRepository(restored_db)
        study = _preset(again, "study")
        assert (study.color, study.icon_key, study.pinned) == ("#010203", "warning", True)
        bookmark = again.get(hand_id)
        assert bookmark is not None and bookmark.tags == ("Study",)
    finally:
        restored_db.close_connection()
