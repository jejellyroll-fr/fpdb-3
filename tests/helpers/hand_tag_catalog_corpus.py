"""The corpus of the tag-catalogue tests (#1082): statements, tables and archives.

The module that uses this holds the contract of a catalogue, of its migration and
of two archive layouts, and pylint caps a module at 1000 lines. What lives here is
only what those cases *prepare*: the statements they run themselves, the table
they put back in its pre-#1082 shape, and the archives they write rather than
export.

Nothing here asserts. A helper that judged would be a test in disguise; these
functions stand a database or an archive up and return it, and every expectation
stays in the test that has it. ``tests/helpers`` is not collected by pytest
(``python_files = test_*.py``), so none of this runs on its own.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from fpdb_3_legacy import hand_bookmarks as hb
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.hand_annotation_model import BOOKMARK_ARCHIVE_FORMAT, normalize_tag_name
from fpdb_3_legacy.hand_bookmarks import HandBookmarkRepository, HandTag

#: The statements the tests run themselves: a table of fixed text, so no query is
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


def run(db: Database, name: str, params: tuple = ()) -> list[tuple]:
    """Run one statement of :data:`STATEMENTS`, returning its rows."""
    cursor = db.get_cursor()
    cursor.execute(STATEMENTS[name], params)
    return [tuple(row) for row in cursor.fetchall()]


def preset_tag(repo: HandBookmarkRepository, key: str) -> HandTag:
    """The visible tag of default preset ``key``."""
    return next(tag for tag in repo.list_tags() if tag.preset_key == key)


def pre_catalogue_table(
    db: Database, *, name: str = "Mine", present: Sequence[str] = (), link_to: int | None = None
) -> None:
    """Put ``HandTags`` back in its pre-#1082 shape, holding one tag the person wrote.

    ``present`` names the catalogue columns the table is left with, so a test can
    stand a database up in the state of one that had already gained some of them:
    the migration pass then has to add only the rest. ``link_to`` assigns the tag to
    that bookmark, the way a database in use carries it.
    """
    display, key = normalize_tag_name(name)
    cursor = db.get_cursor()
    cursor.execute(STATEMENTS["drop_tags"])
    cursor.execute(STATEMENTS["legacy_tags"])
    for column in present:
        cursor.execute(CATALOG_COLUMN_ADDS[column])
    cursor.execute(STATEMENTS["legacy_insert"], (3, display, key, "#123456"))
    if link_to is not None:
        cursor.execute(STATEMENTS["link_tag"], (link_to, 3))
    db.commit()


def downgrade_to_layout_1(archive: dict[str, Any]) -> dict[str, Any]:
    """``archive`` rewritten as the layout 1 file an older build would have written.

    Layout 1 knew nothing of the catalogue, so its tags carry no preset identity, no
    icon, no order and no pin, and its version says 1. Rewriting an export this way
    is how a test asks the importer to read it as one.
    """
    archive["version"] = 1
    for definition in archive["tags"]:
        for field in ("preset_key", "icon_key", "origin", "sort_order", "pinned"):
            definition.pop(field, None)
    return archive


def archived_hand(db: Database) -> dict[str, Any]:
    """The room identity of the first stored hand, in the shape an archive carries it.

    An archive names a hand the way a room does -- site, its code, and the room's
    hand number -- never by an fpdb row id, so a test that writes an archive by hand
    needs this rather than ``_hand_ids()``.
    """
    name, code, hand_no = run(db, "hand_identity")[0]
    return {"site_name": name, "site_code": code, "source_site_id": "1", "site_hand_no": str(hand_no)}


def layout_1_archive(tags: list[dict[str, Any]], bookmarks: list[dict[str, Any]]) -> dict[str, Any]:
    """A layout 1 archive around the definitions and bookmarks a test prepares.

    Layout 1 predates the catalogue: its tags carry no icon, no preset identity, no
    order and no pin, and a restore reads every one of them as a tag its author
    wrote. Writing it here keeps that shape in one place instead of in each case.
    """
    return {
        "format": BOOKMARK_ARCHIVE_FORMAT,
        "version": 1,
        "scope": "fpdb-database",
        "exported_at": "2025-01-01T00:00:00Z",
        "tags": tags,
        "bookmarks": bookmarks,
    }


def layout_1_bookmark(
    hand: dict[str, Any],
    *,
    tags: list[str],
    note: str,
    review_status: str = hb.REVIEW_REVIEWED,
    source: str = hb.SOURCE_MANUAL,
) -> dict[str, Any]:
    """One bookmark of a layout 1 archive, naming its tags by the names they display."""
    return {
        "hand": hand,
        "note": note,
        "review_status": review_status,
        "source": source,
        "tags": tags,
    }


def catalogue_with_a_tag_beside(
    repo: HandBookmarkRepository, *, preset_key: str = "study", renamed: str = "Studying"
) -> tuple[HandTag, HandTag]:
    """Rename the preset ``preset_key`` and write a tag of its own name beside it.

    That is the state that makes a restore ambiguous: the archive it exports holds
    one definition carrying the preset identity under its new name, and one the
    person wrote under the old name with the same look and no identity of its own.
    A database that still calls that preset by its default name resolves both onto
    one row. Returns ``(preset, tag_written_beside)``.
    """
    preset = preset_tag(repo, preset_key)
    repo.rename_tag(preset.name, renamed)
    beside = repo.create_tag(preset.name, color=preset.color, icon_key=preset.icon_key)
    return preset, beside
