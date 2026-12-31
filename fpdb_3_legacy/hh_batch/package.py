"""Private handoff packages built only from reviewed, validated copies (#1631)."""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import tempfile
import zipfile
import zlib
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from . import engine, integrity, inventory, staging
from .contracts import (
    COLLECTION_CODES,
    BatchError,
    BatchOptions,
    IdentityPlan,
    IdRegistry,
    PackageResult,
    PreviewResult,
    Profile,
    Progress,
    Selection,
    TransformContext,
    blocks,
)
from .policies import decode_source, policy_for

_HEADER = re.compile(r"^PokerStars (?:Hand|Game) #\d+:", re.MULTILINE)
_DESCRIPTORS = {
    "room": {"PokerStars"},
    "game": {"Holdem", "Omaha Hi/Lo", "Razz", "Stud", "Stud Hi/Lo", "HORSE", "Mixed"},
    "format": {"tournament"},
    "limit": {"FL", "NL", "PL"},
    "language": {"en"},
}


def _cancel(should_cancel: Callable[[], bool] | None) -> None:
    if should_cancel is not None and should_cancel():
        raise BatchError("package.cancelled")


def _descriptors(values: Mapping[str, Any] | None) -> dict[str, str]:
    if values is None:
        return {}
    if not isinstance(values, Mapping):
        raise BatchError("package.descriptor_rejected", field="unknown")
    result = {}
    for key, value in values.items():
        valid = isinstance(value, str) and (
            value in _DESCRIPTORS.get(key, set())
            or (key == "year" and re.fullmatch(r"(?:19|20)\d{2}", value) is not None)
            or (key == "stakes" and re.fullmatch(r"\d{1,4}(?:\.\d{1,2})?/\d{1,4}(?:\.\d{1,2})?", value) is not None)
        )
        if not valid:
            field = key if key in {*_DESCRIPTORS, "year", "stakes"} else "unknown"
            raise BatchError("package.descriptor_rejected", field=field)
        result[key] = value
    return result


def _selection(selection: Selection, count: int) -> tuple[int, ...]:
    if selection.code and selection.code not in COLLECTION_CODES:
        raise BatchError("package.empty_selection")
    ordinals = tuple(range(1, count + 1)) if selection.hand_ordinals is None else selection.hand_ordinals
    if not ordinals:
        raise BatchError("package.empty_selection", file=selection.file_ordinal)
    if any(type(n) is not int or n < 1 or n > count for n in ordinals) or len(set(ordinals)) != len(ordinals):
        raise BatchError("package.unknown_hand", file=selection.file_ordinal)
    return tuple(sorted(ordinals))


def _blocks(text: str, ordinal: int) -> list[str]:
    # The converter view removes transcript numbering and titles. Each hand
    # retains its own full header, table, seats, actions and summary.
    view = policy_for("PokerStars").converter_view(text)
    headers = list(_HEADER.finditer(view))
    if not headers or view[: headers[0].start()].strip():
        raise BatchError("package.unrecognised_heading", file=ordinal)
    result = []
    for index, match in enumerate(headers):
        end = headers[index + 1].start() if index + 1 < len(headers) else len(view)
        block = view[match.start() : end].strip()
        if "*** SUMMARY ***" not in block:
            raise BatchError("package.incomplete_hand", file=ordinal)
        result.append(block + "\n\n\n")
    return result


def _window(selection: Selection, ordinals: tuple[int, ...], hands: Sequence[Any]) -> None:
    if selection.code not in ("M02", "M04"):
        return
    if (
        ordinals != tuple(range(ordinals[0], ordinals[-1] + 1))
        or (selection.code == "M02" and not 2 <= len(ordinals) <= 5)
        or (selection.code == "M04" and len(ordinals) < 2)
    ):
        raise BatchError("package.window_not_consecutive", file=selection.file_ordinal, case=selection.code)
    chosen = [hands[n - 1] for n in ordinals]
    if any(not hand.tourNo for hand in chosen) or len({hand.tourNo for hand in chosen}) != 1:
        raise BatchError("package.window_across_tournaments", file=selection.file_ordinal, case=selection.code)
    if selection.code == "M02" and len({hand.gametype.get("category") for hand in chosen}) < 2:
        raise BatchError("package.window_without_game_change", file=selection.file_ordinal, case=selection.code)


def _revalidate(
    data: bytes, selection: Selection, expected: int, directory: Path, run: engine._Run, config: Any
) -> tuple[bytes, tuple[int, ...], tuple[str, ...]]:
    ordinal = selection.file_ordinal
    try:
        text = decode_source(data)
        blocks_ = _blocks(text, ordinal)
        if len(blocks_) != expected:
            raise BatchError("package.hand_count_mismatch", file=ordinal)
        ordinals = _selection(selection, expected)
        original = directory / "reviewed.txt"
        extracted = directory / "selected.txt"
        original.write_text("".join(blocks_), encoding="utf-8")
        selected = "".join(blocks_[n - 1] for n in ordinals)
        extracted.write_text(selected, encoding="utf-8")
        before = engine._convert(run, config, "PokerStars", original)
        after = engine._convert(run, config, "PokerStars", extracted)
        if len(before) != expected or len(after) != len(ordinals):
            raise BatchError("package.hand_count_mismatch", file=ordinal)
        _window(selection, ordinals, before)
        context = TransformContext(IdentityPlan(), IdRegistry())
        findings = integrity.verify_file(
            [before[n - 1] for n in ordinals],
            after,
            context,
            before_text=selected,
            after_text=selected,
            file_ordinal=ordinal,
        )
        if blocks(findings):
            raise BatchError("package.revalidation_failed", file=ordinal)
        games = tuple(sorted({str(hand.gametype["category"]) for hand in after}))
        if any(game not in inventory.CONTRIBUTOR_GAMES for game in games):
            raise BatchError("package.format_unsupported", file=ordinal)
        # Preserve the reviewed bytes for whole-file selections.
        return (data if selection.hand_ordinals is None else selected.encode("utf-8")), ordinals, games
    except (engine._Unreadable, UnicodeError, OSError, ValueError, KeyError):
        raise BatchError("package.reparse_failed", file=ordinal) from None
    finally:
        (directory / "reviewed.txt").unlink(missing_ok=True)
        (directory / "selected.txt").unlink(missing_ok=True)


def _write_entry(archive: zipfile.ZipFile, name: str, data: bytes) -> None:
    info = zipfile.ZipInfo(name, date_time=(2000, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = 0o600 << 16
    archive.writestr(info, data)


def _verify_archive(path: Path, entries: Sequence[tuple[str, bytes]], should_cancel: Callable[[], bool] | None) -> str:
    """Verify one immutable snapshot, including every physical ZIP byte."""
    try:
        _cancel(should_cancel)
        data = path.read_bytes()
        with io.BytesIO(data) as file:
            with zipfile.ZipFile(file, "r") as archive:
                members = archive.infolist()
                if archive.comment or [member.filename for member in members] != [name for name, _ in entries]:
                    raise BatchError("package.archive_invalid")
                for member, (_, expected) in zip(members, entries, strict=True):
                    _cancel(should_cancel)
                    if (member.file_size != len(expected) or member.comment or member.extra
                            or member.flag_bits & 1):
                        raise BatchError("package.archive_invalid")
                    with archive.open(member) as stream:
                        offset = 0
                        while chunk := stream.read(1024 * 1024):
                            _cancel(should_cancel)
                            if chunk != expected[offset:offset + len(chunk)]:
                                raise BatchError("package.archive_invalid")
                            offset += len(chunk)
                        if offset != len(expected):
                            raise BatchError("package.archive_invalid")
        # A ZIP may contain bytes outside its central-directory entries.
        # Reconstruct the deterministic archive to reject unaccounted bytes.
        with io.BytesIO() as canonical:
            with zipfile.ZipFile(canonical, "w") as archive:
                for name, content in entries:
                    _cancel(should_cancel)
                    _write_entry(archive, name, content)
            if canonical.getvalue() != data:
                raise BatchError("package.archive_invalid")
        return hashlib.sha256(data).hexdigest()
    except (OSError, EOFError, ValueError, RuntimeError, zipfile.BadZipFile, zlib.error):
        raise BatchError("package.archive_invalid") from None


def _offer(codes: Sequence[str], descriptors: Mapping[str, str]) -> str:
    if not descriptors:
        return ""
    return "\n".join(" · ".join([code, *(descriptors[k] for k in sorted(descriptors))]) for code in codes if code)


def build_package(  # noqa: C901, PLR0912, PLR0915
    preview: PreviewResult,
    selections: Sequence[Selection],
    destination_zip: Path,
    *,
    descriptors: Mapping[str, Any] | None = None,
    progress: Callable[[Progress], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> PackageResult:
    """Build a private archive at a new path; callers publish it atomically."""
    if preview.options.profile is not Profile.CONTRIBUTOR:
        raise BatchError("package.format_unsupported")
    if not selections:
        raise BatchError("package.empty_selection")
    approved = _descriptors(descriptors)
    _cancel(should_cancel)
    staging.check_sources(preview, should_cancel=should_cancel)
    outputs = staging.read_validated_outputs(preview, should_cancel=should_cancel)
    files = [file for file in preview.report.files if file.state.value == "validated"]
    by_ordinal = {file.ordinal: (file, data) for file, (_, data) in zip(files, outputs, strict=True)}
    used: set[int] = set()
    entries: list[tuple[str, bytes]] = []
    manifest_files = []
    selected_hands = 0
    try:
        with tempfile.TemporaryDirectory(prefix="hh-review-") as temporary:
            directory = Path(temporary)
            run = engine._Run(BatchOptions(), (), directory, directory, progress, should_cancel)
            config = engine._config(directory / "config")
            with engine._silenced_logs():
                for index, selection in enumerate(selections, 1):
                    _cancel(should_cancel)
                    if type(selection.file_ordinal) is not int or selection.file_ordinal < 1:
                        raise BatchError("package.unknown_file")
                    if selection.file_ordinal in used:
                        raise BatchError("package.unknown_file", file=selection.file_ordinal)
                    used.add(selection.file_ordinal)
                    if selection.file_ordinal not in by_ordinal:
                        raise BatchError("package.unknown_file", file=selection.file_ordinal)
                    file, data = by_ordinal[selection.file_ordinal]
                    if file.room != "PokerStars" or file.kind != "transcript":
                        raise BatchError("package.format_unsupported", file=selection.file_ordinal)
                    if progress:
                        progress(Progress("validate", index - 1, len(selections), selection.file_ordinal))
                    selected, ordinals, games = _revalidate(data, selection, file.hands, directory, run, config)
                    name = f"history-{index:04d}.txt"
                    entries.append((name, selected))
                    selected_hands += len(ordinals)
                    manifest_files.append(
                        {"file": name, "hands": len(ordinals), "case": selection.code, "games": list(games)}
                    )
    except engine._Cancelled:
        raise BatchError("package.cancelled") from None
    _cancel(should_cancel)
    # The manifest is constructed from fixed fields and validated enums only.
    retained = sorted(
        set(preview.report.retained)
        & {"cards", "actions", "stakes", "prizes", "hand_ids", "tournament_ids", "table_ids", "source_timestamps"}
    )
    masked = {
        key: value
        for key, value in preview.report.masked.items()
        if key in {"hand_ids", "tournament_ids", "table_ids", "names", "time", "chat"}
        and type(value) is int
        and value >= 0
    }
    manifest = {
        "format": "fpdb-hh-private/1",
        "handoff": "private-review",
        "files": manifest_files,
        "selected_hands": selected_hands,
        "masked_categories": sorted(masked),
        "retained": retained,
        "risks": [
            "Distinctive play, cards, stakes and prizes may identify a hand.",
            "Private review does not grant permission for public reuse.",
        ],
    }
    manifest_data = (json.dumps(manifest, ensure_ascii=True, indent=2) + "\n").encode("utf-8")
    _cancel(should_cancel)
    created_identity = None
    try:
        # A package is private even when the caller uses this function
        # directly outside the worker's private staging directory.
        handle = os.open(destination_zip, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        with os.fdopen(handle, "wb") as stream:
            info = os.fstat(stream.fileno())
            created_identity = [info.st_dev, info.st_ino]
            archive_entries = [*entries, ("privacy-report.json", manifest_data)]
            with zipfile.ZipFile(stream, "w") as archive:
                for name, data in archive_entries:
                    _cancel(should_cancel)
                    _write_entry(archive, name, data)
            stream.flush()
            os.fsync(stream.fileno())
        if staging._identity(destination_zip) != created_identity:
            raise BatchError("package.archive_invalid")
        archive_sha256 = _verify_archive(Path(destination_zip), archive_entries, should_cancel)
        staging.check_sources(preview, should_cancel=should_cancel)
        if staging._identity(destination_zip) != created_identity:
            raise BatchError("package.archive_invalid")
        _cancel(should_cancel)
        if progress:
            progress(Progress("save", 1, 1))
    except BaseException as error:
        if created_identity is not None and staging._identity(destination_zip) == created_identity:
            Path(destination_zip).unlink(missing_ok=True)
        if isinstance(error, BatchError):
            raise
        if isinstance(error, (OSError, ValueError, zipfile.BadZipFile)):
            raise BatchError("package.write_failed") from None
        raise
    return PackageResult(
        Path(destination_zip),
        tuple(name for name, _ in entries) + ("privacy-report.json",),
        offer_text=_offer([selection.code for selection in selections], approved),
        archive_sha256=archive_sha256,
    )
