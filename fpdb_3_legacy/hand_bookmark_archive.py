"""Portable, explicit backup and restore for hand-review annotations (#974).

Archives contain only the user's tags and bookmark annotations. They do not
contain hand histories or internal fpdb row ids. Restore matches an exact
``(site name, site code, room hand number)`` identity and reports unresolved
records instead of guessing.
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from fpdb_3_legacy.hand_bookmarks import (
    BOOKMARK_ARCHIVE_FORMAT,
    BOOKMARK_ARCHIVE_VERSION,
    REVIEW_STATUSES,
    BookmarkError,
    BookmarkRestoreResult,
    HandBookmarkRepository,
    normalize_tag_name,
)


def export_archive(repository: HandBookmarkRepository) -> dict[str, Any]:
    """Return all local tags and annotations, including unresolved orphans."""
    tag_defs = [
        {"name": tag.name, "color": tag.color, "description": tag.description} for tag in repository.list_tags()
    ]
    tags_by_bookmark = repository._all_tags()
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
        tag_rows = _restore_tag_definitions(repository, tag_defs, conflicts)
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
            outcome, details = _restore_record(repository, record, tag_rows)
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
    definitions: list[tuple[str, str, str | None, str | None]],
    conflicts: list[dict[str, Any]],
) -> dict[str, tuple[int, str, str | None, str | None]]:
    tag_rows: dict[str, tuple[int, str, str | None, str | None]] = {}
    for display, key, color, description in definitions:
        row = repository._run("tag_find_by_key", (key,)).fetchone()
        if row is None:
            repository._run("tag_insert", (display, key, color, description))
            row = repository._run("tag_find_by_key", (key,)).fetchone()
        if row is None:  # pragma: no cover - insert was just performed
            raise BookmarkError(f"Tag {display!r} could not be restored")
        current = (int(row[0]), str(row[1]), row[2], row[3])
        tag_rows[key] = current
        if current[2:] != (color, description):
            conflicts.append(
                {
                    "kind": "tag-metadata",
                    "tag": display,
                    "reason": "existing tag has different color or description",
                }
            )
    return tag_rows


def _restore_record(
    repository: HandBookmarkRepository,
    record: dict[str, Any],
    tag_rows: dict[str, tuple[int, str, str | None, str | None]],
) -> tuple[str, dict[str, Any]]:
    resolved, reason = _resolve_hand(repository, record)
    if resolved is None:
        return "unresolved", {"hand": record["hand_json"], "reason": reason}
    hand_id, site_id, numeric_hand_no = resolved

    existing = _existing_bookmark(repository, hand_id, record)
    if existing is not None:
        return existing
    tag_keys = record["tag_keys"]
    mismatched = _assigned_tag_metadata_conflicts(record, tag_keys, tag_rows)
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
        tag_row = tag_rows.get(key)
        if tag_row is None:
            raise BookmarkError(f"Tag {name!r} was not available during restore")
        repository._run("tag_link_insert", (bookmark_id, tag_row[0]))
    return "imported", {}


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
) -> tuple[str, dict[str, Any]] | None:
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
    tags = tuple(str(r[0]) for r in repository._run("bookmark_tags_of_one", (bookmark_id,)).fetchall())
    current = repository._build(row, {bookmark_id: tags})
    same_tags = {normalize_tag_name(tag)[1] for tag in current.tags} == {
        normalize_tag_name(tag)[1] for tag in record["tags"]
    }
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
    tag_rows: dict[str, tuple[int, str, str | None, str | None]],
) -> list[str]:
    return [
        name
        for name, key in zip(record["tags"], tag_keys)
        if key in tag_rows and tag_rows[key][2:] != record["tag_meta"][key]
    ]


def _validate_archive(
    archive: Any,
) -> tuple[list[tuple[str, str, str | None, str | None]], list[dict[str, Any]]]:
    if not isinstance(archive, dict):
        raise BookmarkError("Bookmark archive must be a JSON object")
    if archive.get("format") != BOOKMARK_ARCHIVE_FORMAT:
        raise BookmarkError("Not an fpdb hand-bookmark archive")
    version = archive.get("version")
    if isinstance(version, bool) or version != BOOKMARK_ARCHIVE_VERSION:
        raise BookmarkError(f"Unsupported hand-bookmark archive version: {version!r}")
    if archive.get("scope") != "fpdb-database":
        raise BookmarkError("Bookmark archive has an unsupported ownership scope")
    raw_tags, raw_bookmarks = archive.get("tags"), archive.get("bookmarks")
    if not isinstance(raw_tags, list) or not isinstance(raw_bookmarks, list):
        raise BookmarkError("Bookmark archive must contain tag and bookmark lists")
    tag_defs, tag_metadata = _validate_tags(raw_tags)
    records = _validate_bookmarks(raw_bookmarks, tag_metadata)
    return tag_defs, records


def _validate_tags(
    raw_tags: list[Any],
) -> tuple[list[tuple[str, str, str | None, str | None]], dict[str, tuple[str | None, str | None]]]:
    definitions = []
    metadata: dict[str, tuple[str | None, str | None]] = {}
    for raw in raw_tags:
        if not isinstance(raw, dict):
            raise BookmarkError("Each archived tag must be an object")
        raw_name = raw.get("name")
        if not isinstance(raw_name, str):
            raise BookmarkError("An archived tag name must be text")
        display, key = normalize_tag_name(raw_name)
        color, description = raw.get("color"), raw.get("description")
        if color is not None and (
            not isinstance(color, str)
            or len(color) != 7
            or color[0] != "#"
            or any(ch not in "0123456789abcdefABCDEF" for ch in color[1:])
        ):
            raise BookmarkError(f"Not a #rrggbb color: {color!r}")
        if description is not None and not isinstance(description, str):
            raise BookmarkError("An archived tag description must be text or null")
        if key in metadata:
            raise BookmarkError(f"Duplicate normalized tag in archive: {display!r}")
        metadata[key] = (color, description)
        definitions.append((display, key, color, description))
    return definitions, metadata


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
    tag_metadata: dict[str, tuple[str | None, str | None]],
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
    tag_metadata: dict[str, tuple[str | None, str | None]],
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
