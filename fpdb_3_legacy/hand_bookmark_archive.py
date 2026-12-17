"""Portable, explicit backup and restore for hand-review annotations (#974, #1082).

Archives contain only the user's tags and bookmark annotations. They do not
contain hand histories or internal fpdb row ids. Restore matches an exact
``(site name, site code, room hand number)`` identity and reports unresolved
records instead of guessing.

Layout 2 (#1082) adds the catalogue metadata of a tag to its definition: the
semantic icon, the preset it belongs to, its order and its pin. Layout 1 archives
are still imported, explicitly: their tags carry no catalogue metadata, so every
one of them is read as a tag their author wrote, with the generic icon and no
position, exactly as layout 1 meant it. A tag is matched to a local one by its
preset identity first and by its normalized name second, so a catalogue restored
into another language lands on the same presets instead of duplicating them, and
its displayed name is still never used to relink a saved filter.

Matching on the name is a weaker claim than matching on identity, and the restore
only trusts it as far as it goes: when the local row's metadata are not the
archive's, the archive's colour and icon describe a tag this database does not
have, so they are reported and never applied. That is what keeps a layout 1
archive restorable into a database born with the default catalogue, whose presets
already hold the names those tags use (#1082). Two definitions can therefore land
on one row, and a record naming both is reported as a conflict instead of being
linked twice: a duplicate link raises on the table's uniqueness and would take the
whole restore down with it.
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from fpdb_3_legacy.hand_annotation_model import (
    BOOKMARK_ARCHIVE_FORMAT,
    BOOKMARK_ARCHIVE_VERSION,
    BOOKMARK_ARCHIVE_VERSIONS,
    MAX_TAG_PRESET_KEY,
    MAX_TAG_SORT_ORDER,
    REVIEW_STATUSES,
    TAG_ORIGIN_PRESET,
    TAG_ORIGIN_USER,
    TAG_ORIGINS,
    BookmarkError,
    BookmarkRestoreResult,
    HandTag,
    normalize_tag_name,
    validate_tag_color,
    validate_tag_icon,
)

if TYPE_CHECKING:
    # Only ever a parameter annotation: the repository and this archive call each
    # other, so importing it at runtime would make the pair a cycle (#1082).
    from fpdb_3_legacy.hand_bookmarks import HandBookmarkRepository


@dataclass(frozen=True)
class _ArchivedIdentity:
    """What names an archived tag: its displayed name, its comparison key and its preset."""

    display: str
    key: str
    preset_key: str | None
    origin: str
    sort_order: int


@dataclass(frozen=True)
class _ArchivedTag:
    """One tag definition read out of an archive, whatever layout it came from."""

    identity: _ArchivedIdentity
    color: str | None
    description: str | None
    icon_key: str | None
    pinned: bool
    hidden: bool

    @property
    def metadata(self) -> tuple[str | None, str | None, str | None, bool]:
        """What a conflict compares: the tag's own visual metadata, not its name or id.

        Order is left out on purpose. It is a local presentation choice, and a
        database whose person reordered their catalogue is not in conflict with an
        archive that was written before they did. ``hidden`` is left out for the
        same reason: whether this database still offers a preset is a decision the
        person made here, and restoring an archive must not argue with it -- what
        it must not do is hand the tag back to an annotation, which is decided per
        bookmark in :func:`_restore_record` (#1082).
        """
        return (self.color, self.description, self.icon_key, self.pinned)


@dataclass(frozen=True)
class _RestoredTags:
    """How an archive's tag definitions landed in this database.

    ``same_tag`` holds the keys whose local row *is* the archived tag rather than
    one that merely holds its name: the difference decides whether the archive's
    metadata describes this row (a genuine disagreement, reported per bookmark) or
    describes a tag this database does not have (in which case applying it to a
    namesake would be wrong, not disputed).

    ``collapsed`` names the local tag ids that more than one archived definition
    resolved to. A name-only match against a tag the archive knew by another
    identity -- the preset a database is born with, a tag the person wrote beside
    it -- can put two definitions on one row; linking both would insert the same
    link twice and lose the whole restore to a constraint error (#1082).
    """

    by_key: dict[str, HandTag]
    same_tag: frozenset[str]
    collapsed: dict[int, tuple[str, ...]]


def export_archive(repository: HandBookmarkRepository) -> dict[str, Any]:
    """Return all local tags and annotations, including unresolved orphans.

    The definitions are the visible catalogue plus every tag an exported bookmark
    still carries, a hidden one included: a bookmark that names a tag the archive
    does not define is a record no restore accepts, and a backup nobody can read
    back is worse than one that says a tag had been hidden (#1082).
    """
    tags_by_bookmark = repository._all_tags()
    tag_defs = [
        {
            "name": tag.name,
            "color": tag.color,
            "description": tag.description,
            "icon_key": tag.icon_key,
            "preset_key": tag.preset_key,
            "origin": tag.origin,
            "sort_order": tag.sort_order,
            "pinned": tag.pinned,
            "hidden": tag.hidden,
        }
        for tag in _exported_tags(repository, tags_by_bookmark)
    ]
    rows = repository._run("bookmark_export_all").fetchall()
    bookmarks: list[dict[str, Any]] = []
    for row in rows:
        bookmarks.append(
            {
                "hand": {
                    "site_name": None if row[9] is None else str(row[9]),
                    "site_code": None if row[10] is None else str(row[10]),
                    "source_site_id": str(row[2]),
                    "site_hand_no": str(row[3]),
                },
                "note": str(row[4] or ""),
                "review_status": str(row[5]),
                "source": str(row[6]),
                "tags": list(tags_by_bookmark.get(int(row[0]), ())),
            }
        )
    bookmarks.sort(
        key=lambda item: (
            item["hand"]["site_name"] or "",
            item["hand"]["site_code"] or "",
            item["hand"]["site_hand_no"],
            item["hand"]["source_site_id"],
        )
    )
    return {
        "format": BOOKMARK_ARCHIVE_FORMAT,
        "version": BOOKMARK_ARCHIVE_VERSION,
        "scope": "fpdb-database",
        "exported_at": datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "tags": tag_defs,
        "bookmarks": bookmarks,
    }


def _exported_tags(
    repository: HandBookmarkRepository,
    tags_by_bookmark: dict[int, tuple[str, ...]],
) -> list[HandTag]:
    """The tag definitions an archive needs: the visible catalogue, plus what its bookmarks still name.

    A hidden tag normally has no assignments -- hiding one through the repository
    takes them with it -- but a database written by an older build can still carry
    some. Its definition is exported as hidden rather than left out, so the archive
    stays importable and the tag is not brought back as a visible one.
    """
    named = {normalize_tag_name(name)[1] for names in tags_by_bookmark.values() for name in names}
    visible = repository.list_tags()
    covered = {normalize_tag_name(tag.name)[1] for tag in visible}
    referenced = [
        tag
        for tag in repository.list_tags(include_hidden=True)
        if tag.hidden and normalize_tag_name(tag.name)[1] in named - covered
    ]
    return [*visible, *referenced]


def restore_archive(
    repository: HandBookmarkRepository,
    archive: Any,
) -> BookmarkRestoreResult:
    """Restore exact room identities without guessing or overwriting conflicts."""
    tag_defs, records = _validate_archive(archive)
    unresolved: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    imported = 0
    unchanged = 0

    def work() -> None:
        nonlocal imported, unchanged
        tags = _restore_tag_definitions(repository, tag_defs, conflicts)
        for record in records:
            if record["duplicate_identity"]:
                conflicts.append(
                    {
                        "kind": "bookmark",
                        "hand": record["hand_json"],
                        "reason": "archive has multiple annotations with this room identity; kept in archive",
                    }
                )
                continue
            outcome, details = _restore_record(repository, record, tags)
            if outcome == "imported":
                imported += 1
            elif outcome == "unchanged":
                unchanged += 1
            elif outcome == "unresolved":
                unresolved.append(details)
            elif outcome == "conflict":
                conflicts.append(details)

    repository._transaction(work)
    return BookmarkRestoreResult(imported, unchanged, tuple(unresolved), tuple(conflicts))


def _restore_tag_definitions(
    repository: HandBookmarkRepository,
    definitions: list[_ArchivedTag],
    conflicts: list[dict[str, Any]],
) -> _RestoredTags:
    """Make every archived tag available locally, by preset identity first, then by name.

    A definition lands on a tag this database already has only when that tag is the
    same tag: the same preset identity, or a tag its author wrote under the same
    name. A name held by the catalogue the database was born with is a different
    tag, and the archived definition is read as a namesake of it -- see
    :meth:`_RestoredTags.same_tag` and :func:`_assigned_tag_metadata_conflicts`.
    """
    by_key: dict[str, HandTag] = {}
    same_tag: set[str] = set()
    landed: dict[int, list[str]] = {}
    local_by_id: dict[int, HandTag] = {}
    for definition in definitions:
        current, by_identity = _local_tag_for(repository, definition)
        if current is None:
            current = _insert_archived_tag(repository, definition)
            by_identity = True
        by_key[definition.identity.key] = current
        local_by_id[current.id] = current
        if by_identity or current.origin == definition.identity.origin == TAG_ORIGIN_USER:
            same_tag.add(definition.identity.key)
        landed.setdefault(current.id, []).append(definition.identity.display)
        if definition.metadata != _metadata_of(current):
            conflicts.append(
                {
                    "kind": "tag-metadata",
                    "tag": definition.identity.display,
                    "reason": "existing tag has different colour, description, icon or pin",
                }
            )
    collapsed = {tag_id: tuple(names) for tag_id, names in landed.items() if len(names) > 1}
    for tag_id, names in collapsed.items():
        conflicts.append(
            {
                "kind": "tag-collision",
                "tags": list(names),
                "reason": (
                    f"{' and '.join(names)} are two tags of this archive, but only one tag here answers to "
                    f"both -- the one it calls {local_by_id[tag_id].name!r}. The annotations naming both are "
                    "reported rather than linked twice, and stay in the archive."
                ),
            }
        )
    return _RestoredTags(by_key=by_key, same_tag=frozenset(same_tag), collapsed=collapsed)


def _local_tag_for(repository: HandBookmarkRepository, definition: _ArchivedTag) -> tuple[HandTag | None, bool]:
    """The local tag an archived definition is, and whether it is that tag's own self.

    A preset is recognised by its stable key, so a catalogue restored into another
    language finds the same preset instead of creating a second tag beside it. The
    second element says the match was made on identity; a match on the name alone
    returns False, because the row found that way may belong to somebody else -- the
    preset a database was born with, or a tag written beside it.
    """
    if definition.identity.preset_key is not None:
        by_preset = repository._tag_row_by_preset(definition.identity.preset_key)
        if by_preset is not None:
            return by_preset, True
    return repository._tag_row(definition.identity.key), False


def _metadata_of(tag: HandTag) -> tuple[str | None, str | None, str | None, bool]:
    return (tag.color, tag.description, tag.icon_key, tag.pinned)


def _insert_archived_tag(repository: HandBookmarkRepository, definition: _ArchivedTag) -> HandTag:
    """Store an archived tag this database lacks, keeping its preset identity when free.

    A definition archived as hidden stays hidden: it records a preset the person
    had removed, and a restore that put it back into every picker would undo that
    removal instead of recording it.
    """
    repository._run(
        "tag_insert",
        (
            definition.identity.display,
            definition.identity.key,
            definition.color,
            definition.description,
            definition.identity.origin,
            definition.identity.preset_key,
            definition.icon_key,
            definition.identity.sort_order,
            definition.pinned,
            definition.hidden,
        ),
    )
    row = repository._run("tag_find_by_key", (definition.identity.key,)).fetchone()
    if row is None:  # pragma: no cover - the insert above just stored it
        raise BookmarkError(f"Tag {definition.identity.display!r} could not be restored")
    return HandTag(
        id=int(row[0]),
        name=str(row[1]),
        color=row[2],
        description=row[3],
        icon_key=row[4],
        preset_key=row[5],
        origin=str(row[6]),
        sort_order=int(row[7]),
        pinned=bool(row[8]),
        hidden=bool(row[9]),
    )


def _restore_record(
    repository: HandBookmarkRepository,
    record: dict[str, Any],
    tags: _RestoredTags,
) -> tuple[str, dict[str, Any]]:
    tag_keys = record["tag_keys"]
    twice = _collapsed_tag_names(record, tag_keys, tags)
    if twice:
        return "conflict", {
            "kind": "bookmark",
            "hand": record["hand_json"],
            "reason": "two archived tags resolve to one tag here, so the record was kept: " + ", ".join(twice),
        }
    resolved, reason = _resolve_hand(repository, record)
    if resolved is None:
        return "unresolved", {"hand": record["hand_json"], "reason": reason}
    hand_id, site_id, numeric_hand_no = resolved

    existing = _existing_bookmark(repository, hand_id, record, tags)
    if existing is not None:
        return existing
    withdrawn = [name for name, key in zip(record["tags"], tag_keys) if tags.by_key[key].hidden]
    if withdrawn:
        return "conflict", {
            "kind": "bookmark",
            "hand": record["hand_json"],
            "reason": "tag removed in this database; the record was kept: " + ", ".join(withdrawn),
        }
    mismatched = _assigned_tag_metadata_conflicts(record, tag_keys, tags)
    if mismatched:
        return "conflict", {
            "kind": "bookmark",
            "hand": record["hand_json"],
            "reason": "assigned tag metadata conflicts: " + ", ".join(mismatched),
        }

    repository._run(
        "bookmark_insert",
        (hand_id, site_id, numeric_hand_no, record["note"], record["status"], record["source"]),
    )
    bookmark_row = repository._run("bookmark_find_live_id", (hand_id,)).fetchone()
    if bookmark_row is None:
        raise BookmarkError(f"Hand {record['hand_json']!r} could not be restored")
    bookmark_id = int(bookmark_row[0])
    for name, key in zip(record["tags"], tag_keys):
        tag_row = tags.by_key.get(key)
        if tag_row is None:
            raise BookmarkError(f"Tag {name!r} was not available during restore")
        repository._run("tag_link_insert", (bookmark_id, tag_row.id))
    return "imported", {}


def _collapsed_tag_names(record: dict[str, Any], tag_keys: list[str], tags: _RestoredTags) -> list[str]:
    """The archived tag names this record would link twice, empty when it would not.

    A record naming two definitions that resolved to one local row cannot be stored
    as it stands: the second link is a duplicate. Naming both lets the report say
    which two they were, instead of an integrity error that takes the restore down.
    """
    seen: dict[int, str] = {}
    twice: list[str] = []
    for name, key in zip(record["tags"], tag_keys):
        tag_id = tags.by_key[key].id
        if tag_id in seen:
            twice.append(seen[tag_id])
            twice.append(name)
        else:
            seen[tag_id] = name
    return _unique(twice)


def _unique(names: list[str]) -> list[str]:
    """The names, in the order they were first named, without a repeat."""
    return list(dict.fromkeys(names))


def _resolve_hand(
    repository: HandBookmarkRepository,
    record: dict[str, Any],
) -> tuple[tuple[int, int, int] | None, str]:
    name, code, hand_no = record["hand"]
    if not name or not code:
        return None, "source room identity is unavailable"
    try:
        numeric_hand_no = int(hand_no, 10)
    except ValueError:
        return None, "room hand number is not numeric"
    if numeric_hand_no < 0:
        return None, "room hand number is invalid"

    matches = repository._run("bookmark_export_hand_identity", (name, code, numeric_hand_no)).fetchall()
    if not matches:
        return None, "matching hand is not stored"
    if len(matches) != 1:
        return None, "room identity matches multiple hands"
    return (int(matches[0][0]), int(matches[0][1]), numeric_hand_no), ""


def _existing_bookmark(
    repository: HandBookmarkRepository,
    hand_id: int,
    record: dict[str, Any],
    tags: _RestoredTags,
) -> tuple[str, dict[str, Any]] | None:
    """What to do with a bookmark this database already stores for ``hand_id``.

    Its tags are compared as the local ids the archived definitions resolved to,
    never as names: a preset renamed or translated here is the same tag, and
    restoring an archive into that catalogue must find the record unchanged
    instead of reporting a conflict about a name only the archive uses (#1082).
    """
    existing = repository._run("bookmark_find_any_id", (hand_id,)).fetchone()
    if existing is None:
        return None
    bookmark_id = int(existing[0])
    if repository._run("bookmark_find_live_id", (hand_id,)).fetchone() is None:
        return "conflict", {
            "kind": "bookmark",
            "hand": record["hand_json"],
            "reason": "orphan occupies the stored hand id",
        }
    row = repository._run("bookmark_select_by_id", (bookmark_id,)).fetchone()
    if row is None:
        return None
    # The tags come from the id comparison below, so the name map is not read here.
    current = repository._build(row, {})
    current_ids = {int(link[0]) for link in repository._run("bookmark_tag_ids_of_one", (bookmark_id,)).fetchall()}
    same_tags = current_ids == {tags.by_key[key].id for key in record["tag_keys"]}
    same_values = (
        current.note == record["note"]
        and current.review_status == record["status"]
        and current.source == record["source"]
        and same_tags
    )
    if same_values:
        return "unchanged", {}
    return "conflict", {
        "kind": "bookmark",
        "hand": record["hand_json"],
        "reason": "existing annotation differs; it was kept",
    }


def _assigned_tag_metadata_conflicts(
    record: dict[str, Any],
    tag_keys: list[str],
    tags: _RestoredTags,
) -> list[str]:
    """The tags whose local row disagrees with what the archive recorded about them.

    Only a tag this database holds as the same tag is compared. An archived tag that
    merely shares a name with one here -- the presets a database is born with carry
    the default names, and a layout 1 archive's tags are the author's own -- is not
    in conflict with its namesake: the archive's colour and icon describe a tag this
    database does not have, and rejecting the annotation would restore nothing into a
    database that holds nothing (#1082).
    """
    return [
        name
        for name, key in zip(record["tags"], tag_keys)
        if key in tags.same_tag and _metadata_of(tags.by_key[key]) != record["tag_meta"][key]
    ]


def _validate_archive(
    archive: Any,
) -> tuple[list[_ArchivedTag], list[dict[str, Any]]]:
    if not isinstance(archive, dict):
        raise BookmarkError("Bookmark archive must be a JSON object")
    if archive.get("format") != BOOKMARK_ARCHIVE_FORMAT:
        raise BookmarkError("Not an fpdb hand-bookmark archive")
    version = archive.get("version")
    if isinstance(version, bool) or version not in BOOKMARK_ARCHIVE_VERSIONS:
        raise BookmarkError(f"Unsupported hand-bookmark archive version: {version!r}")
    if archive.get("scope") != "fpdb-database":
        raise BookmarkError("Bookmark archive has an unsupported ownership scope")
    raw_tags, raw_bookmarks = archive.get("tags"), archive.get("bookmarks")
    if not isinstance(raw_tags, list) or not isinstance(raw_bookmarks, list):
        raise BookmarkError("Bookmark archive must contain tag and bookmark lists")
    tag_defs, tag_metadata = _validate_tags(raw_tags, int(version))
    records = _validate_bookmarks(raw_bookmarks, tag_metadata)
    return tag_defs, records


def _validate_tags(
    raw_tags: list[Any],
    version: int,
) -> tuple[list[_ArchivedTag], dict[str, tuple[str | None, str | None, str | None, bool]]]:
    """Read the archived tag definitions; layout 1 carries no catalogue metadata.

    A layout 1 tag was written before the catalogue existed, so it is read as a tag
    its author wrote -- no preset identity, the generic icon, no position, no pin --
    rather than refusing the archive or inventing a preset for it.
    """
    definitions = []
    metadata: dict[str, tuple[str | None, str | None, str | None, bool]] = {}
    preset_keys: dict[str, str] = {}
    for raw in raw_tags:
        if not isinstance(raw, dict):
            raise BookmarkError("Each archived tag must be an object")
        raw_name = raw.get("name")
        if not isinstance(raw_name, str):
            raise BookmarkError("An archived tag name must be text")
        display, key = normalize_tag_name(raw_name)
        try:
            color = validate_tag_color(raw.get("color"))
            icon_key = validate_tag_icon(raw.get("icon_key"))
        except BookmarkError as exc:
            raise BookmarkError(f"Archived tag {display!r}: {exc}") from exc
        description = raw.get("description")
        if description is not None and not isinstance(description, str):
            raise BookmarkError("An archived tag description must be text or null")
        if key in metadata:
            raise BookmarkError(f"Duplicate normalized tag in archive: {display!r}")
        identity = _ArchivedIdentity(
            display=display,
            key=key,
            preset_key=_archived_preset_key(raw, version, display),
            origin=_archived_origin(raw, version),
            sort_order=_archived_position(raw, version, display),
        )
        if identity.preset_key is not None:
            if identity.origin != TAG_ORIGIN_PRESET:
                raise BookmarkError(f"Archived tag {display!r} has a preset key but is not a preset")
            if identity.preset_key in preset_keys:
                raise BookmarkError(f"Duplicate preset in archive: {identity.preset_key!r}")
            preset_keys[identity.preset_key] = display
        definition = _ArchivedTag(
            identity=identity,
            color=color,
            description=description,
            icon_key=icon_key,
            pinned=_archived_flag(raw, "pinned"),
            hidden=_archived_flag(raw, "hidden"),
        )
        metadata[key] = definition.metadata
        definitions.append(definition)
    return definitions, metadata


def _archived_preset_key(raw: dict[str, Any], version: int, display: str) -> str | None:
    """The preset identity of an archived tag; layout 1 has none."""
    if version < 2:
        return None
    value = raw.get("preset_key")
    if value is None:
        return None
    if not isinstance(value, str) or not value or len(value) > MAX_TAG_PRESET_KEY:
        raise BookmarkError(f"Archived tag {display!r} has a malformed preset key")
    return value


def _archived_origin(raw: dict[str, Any], version: int) -> str:
    """Who owns the archived definition; a layout 1 tag was always the person's own."""
    if version < 2:
        return TAG_ORIGIN_USER
    value = raw.get("origin", TAG_ORIGIN_USER)
    if value not in TAG_ORIGINS:
        raise BookmarkError(f"Archived tag origin is unknown: {value!r}")
    return str(value)


def _archived_position(raw: dict[str, Any], version: int, display: str) -> int:
    if version < 2:
        return 0
    value = raw.get("sort_order", 0)
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= MAX_TAG_SORT_ORDER:
        raise BookmarkError(f"Archived tag {display!r} has a malformed position")
    return value


def _archived_flag(raw: dict[str, Any], field: str) -> bool:
    value = raw.get(field, False)
    if not isinstance(value, bool):
        raise BookmarkError(f"Archived tag {field} must be a boolean")
    return value


def _non_empty_text(value: Any) -> bool:
    return isinstance(value, str) and bool(value)


def _identity_is_well_formed(name: Any, code: Any, source_site_id: Any, hand_no: Any) -> bool:
    """A hand number and source site id are text; the room name and code come together or not at all."""
    if not (_non_empty_text(hand_no) and _non_empty_text(source_site_id)):
        return False
    if (name is None) != (code is None):
        return False
    return name is None or (_non_empty_text(name) and _non_empty_text(code))


def _validate_bookmarks(
    raw_bookmarks: list[Any],
    tag_metadata: dict[str, tuple[str | None, str | None, str | None, bool]],
) -> list[dict[str, Any]]:
    records = []
    keys: list[tuple[str, str, str]] = []
    key_counts: dict[tuple[str, str, str], int] = {}
    for raw in raw_bookmarks:
        if not isinstance(raw, dict):
            raise BookmarkError("Each archived bookmark must be an object")
        identity = raw.get("hand")
        if not isinstance(identity, dict):
            raise BookmarkError("Each archived bookmark must include a hand identity")
        name, code, source_site_id, hand_no = (
            identity.get("site_name"),
            identity.get("site_code"),
            identity.get("source_site_id"),
            identity.get("site_hand_no"),
        )
        if not _identity_is_well_formed(name, code, source_site_id, hand_no):
            raise BookmarkError("Archived hand identity is malformed")
        # The helper has just checked these are text; say so to the type checker.
        hand_no = cast(str, hand_no)
        source_site_id = cast(str, source_site_id)
        key = (
            name if name is not None else f"unresolved-site:{source_site_id}",
            code or "",
            hand_no,
        )
        keys.append(key)
        key_counts[key] = key_counts.get(key, 0) + 1
        records.append(_validate_bookmark(raw, identity, name, code, hand_no, tag_metadata))
    for record, key in zip(records, keys):
        record["duplicate_identity"] = key_counts[key] > 1
    return records


def _validate_bookmark(
    raw: dict[str, Any],
    identity: dict[str, Any],
    name: str | None,
    code: str | None,
    hand_no: str,
    tag_metadata: dict[str, tuple[str | None, str | None, str | None, bool]],
) -> dict[str, Any]:
    note, source = raw.get("note"), raw.get("source")
    status, raw_names = raw.get("review_status"), raw.get("tags")
    if not isinstance(note, str):
        raise BookmarkError("An archived note must be text")
    if not isinstance(source, str) or not source or len(source) > 16:
        raise BookmarkError("An archived source must be 1 to 16 characters")
    if status not in REVIEW_STATUSES:
        raise BookmarkError(f"Unknown review status: {status!r}")
    if not isinstance(raw_names, list) or any(not isinstance(tag, str) for tag in raw_names):
        raise BookmarkError("Archived bookmark tags must be a list of names")
    tags, tag_keys, seen_tags = [], [], set()
    for name_value in raw_names:
        display, key = normalize_tag_name(name_value)
        if key in seen_tags:
            raise BookmarkError(f"Duplicate tag assignment in archived bookmark: {display!r}")
        if key not in tag_metadata:
            raise BookmarkError(f"Archived bookmark refers to missing tag definition: {display!r}")
        seen_tags.add(key)
        tags.append(display)
        tag_keys.append(key)
    return {
        "hand": (name, code, hand_no),
        "hand_json": dict(identity),
        "note": note,
        "status": status,
        "source": source,
        "tags": tags,
        "tag_keys": tag_keys,
        "tag_meta": tag_metadata,
    }


def export_archive_file(
    repository: HandBookmarkRepository,
    path: str | os.PathLike[str],
    *,
    overwrite: bool = False,
) -> int:
    """Write a complete annotation archive atomically; refuse overwrite by default."""
    target = Path(path)
    payload = (json.dumps(export_archive(repository), ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    temporary: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", dir=target.parent, prefix=f".{target.name}.", suffix=".tmp", delete=False
        ) as stream:
            temporary = stream.name
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        if overwrite:
            os.replace(temporary, target)
            temporary = None
        else:
            os.link(temporary, target)
        return len(payload)
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass


def restore_archive_file(
    repository: HandBookmarkRepository,
    path: str | os.PathLike[str],
) -> BookmarkRestoreResult:
    """Read and validate a UTF-8 archive, then restore exact matches."""
    try:
        raw = Path(path).read_text(encoding="utf-8")
        archive: Any = json.loads(raw, object_pairs_hook=_unique_object)
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        raise BookmarkError(f"Could not read hand-bookmark archive: {exc}") from exc
    return restore_archive(repository, archive)


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key!r}")
        result[key] = value
    return result
