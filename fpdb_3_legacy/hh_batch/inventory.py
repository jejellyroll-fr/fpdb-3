"""What a selection of files and folders holds (#1626).

:func:`collect_inputs` walks the selection, reads every file once and says, per
file, whether a profile can process it and why not. It recognises rooms with the
importer's own :class:`~fpdb_3_legacy.IdentifySite.IdentifySite`, without user
configuration. The batch worker owns traversal, file reads and detection so
the application does not share converter state or read history content.
"""

from __future__ import annotations

import hashlib
import os
import stat
from collections.abc import Iterable
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import fpdb_3_legacy

from .contracts import InputStatus, SourceItem

#: Rooms with a contributor privacy policy.
CONTRIBUTOR_ROOMS = frozenset({"PokerStars"})
#: Rooms the developer fixture workflow (#735) has tests for.
FIXTURE_ROOMS = frozenset({"PokerStars", "Unibet", "Winamax"})
#: A hand history far larger than any client writes is not read into memory.
MAX_FILE_SIZE = 200 * 1024 * 1024


def config_template() -> Path:
    """The example configuration: in the package, or where the application finds it."""
    package = Path(fpdb_3_legacy.__file__).resolve().parent
    for template in (package / "HUD_config.xml.example", package.parent / "HUD_config.xml.example"):
        if template.is_file():
            return template
    # PyOxidizer and build_fpdb.sh builds ship it outside the package.
    from fpdb_3_legacy.Configuration import _find_example_config

    return Path(_find_example_config("HUD_config.xml"))


# Supported only for the conservative transcript grammar and verified settlements.
CONTRIBUTOR_GAMES = ("27_3draw", "holdem", "omahahilo", "razz", "studhi", "studhilo")


def room_capabilities() -> dict[str, dict[str, dict[str, Any]]]:
    """What each profile can do per room. Only what is tested is declared."""
    capabilities: dict[str, dict[str, dict[str, Any]]] = {}
    for room in sorted(CONTRIBUTOR_ROOMS | FIXTURE_ROOMS):
        contributor = room in CONTRIBUTOR_ROOMS
        capabilities[room] = {
            "contributor": {
                "supported": contributor,
                "languages": ["en"] if contributor else [],
                "formats": ["tournament_transcript"] if contributor else [],
                # Each is validated end to end by tests/test_hh_batch_mixed_games.py.
                "games": list(CONTRIBUTOR_GAMES) if contributor else [],
            },
            "developer_fixture": {"supported": room in FIXTURE_ROOMS},
        }
    return capabilities


def _detector() -> Any:
    """The importer's room detection, without a user configuration.

    Only the converter matters here, so the choice of a network skin, which is
    what needs the user's configured folders, is left out.
    """
    from defusedxml import ElementTree

    from fpdb_3_legacy.IdentifySite import IdentifySite

    class Detector(IdentifySite):
        def _select_pokerstars_skin_site(self, path, whole_file, fallback_site):  # noqa: ARG002
            return fallback_site

        def _select_winning_skin_site(self, path, fallback_site):  # noqa: ARG002
            return fallback_site

        def _select_ipoker_skin_site(self, path, fallback_site, whole_file=""):  # noqa: ARG002
            return fallback_site

        def _select_partypoker_skin_site(self, path, fallback_site):  # noqa: ARG002
            return fallback_site

        def _undecided_ipoker_hero(self, path, whole_file):  # noqa: ARG002
            return None

        def _name_ipoker_export(self, f, whole_file, hero_regex):  # noqa: ARG002
            return "iPoker"

    root = ElementTree.parse(config_template()).getroot()
    converters = {
        element.get("site"): SimpleNamespace(
            converter=element.get("converter"), summaryImporter=element.get("summaryImporter")
        )
        for element in root.iter("hhc")
    }
    return Detector(None, hhcs=converters)


def detect_room(detector: Any, text: str) -> tuple[str, bool]:
    """The converter recognising ``text``, and whether it recognises its first line."""
    try:
        # The path only matters to the skin selection the detector leaves out.
        found = detector.idSite("history.txt", text, "utf-8")
    except Exception:  # an unrecognisable file must not end the scan
        return "", False
    if not found or found.site is None:
        return "", False
    pattern = found.site.re_SumIdentify if found.ftype == "summary" else found.site.re_Identify
    first = next((line for line in text.split("\n") if line.strip()), "")
    return found.site.filter_name, pattern is None or bool(pattern.search(first))


class _Walk:
    """One traversal: the items found, and what was already seen."""

    def __init__(self, roots: list[Path], exclude: Path | None) -> None:
        self.roots = [os.path.realpath(root) for root in roots]
        self.excluded = self._key(exclude) if exclude is not None else None
        self.seen: set[tuple[int, int]] = set()
        self.found: dict[Path, str] = {}  # path -> reason it cannot be read, or ""

    @staticmethod
    def _key(path: Path) -> tuple[int, int] | None:
        try:
            info = path.stat()
        except OSError:
            return None
        return info.st_dev, info.st_ino

    def _in_output(self, path: Path) -> bool:
        if self.excluded is None:
            return False
        real = Path(os.path.realpath(path))
        return any(self._key(parent) == self.excluded for parent in (real, *real.parents))

    def _in_selection(self, path: Path) -> bool:
        real = os.path.realpath(path)
        return any(real == root or real.startswith(os.path.join(root, "")) for root in self.roots)

    def visit(self, path: Path, *, selected: bool) -> None:
        try:
            info = path.stat()
        except FileNotFoundError:
            self.found[path] = "inventory.broken_link" if path.is_symlink() else "inventory.missing"
            return
        except OSError:  # a link to itself, or a folder that cannot be entered
            self.found[path] = "inventory.broken_link" if path.is_symlink() else "inventory.unreadable"
            return
        if not selected and path.is_symlink() and not self._in_selection(path):
            # A link must not widen the selection to files the user never chose.
            self.found[path] = "inventory.link_outside_selection"
            return
        if self._in_output(path):
            self.found[path] = "inventory.inside_output"
            return
        # The same file or folder reached twice, whatever its spelling or link.
        key = info.st_dev, info.st_ino
        if key in self.seen:
            return
        self.seen.add(key)
        if stat.S_ISDIR(info.st_mode):
            self._directory(path)
        elif stat.S_ISREG(info.st_mode):
            self.found[path] = ""
        else:
            self.found[path] = "inventory.not_regular_file"

    def _directory(self, path: Path) -> None:
        from fpdb_3_legacy.import_failure_cache import is_sidecar_file

        try:
            children = sorted(path.iterdir())
        except OSError:
            self.found[path] = "inventory.unreadable"
            return
        # Real entries first: a link to one of them then adds nothing.
        for child in sorted(children, key=lambda entry: entry.is_symlink()):
            if not child.is_dir() and is_sidecar_file(child.name):
                continue  # .DS_Store and the like are never histories
            self.visit(child, selected=False)


_STATUS_OF_REASON = {
    "inventory.inside_output": InputStatus.UNSUPPORTED,
    "inventory.link_outside_selection": InputStatus.UNSUPPORTED,
}


def _read_source(path: Path) -> bytes | SourceItem:
    """Read a bounded regular file, rejecting changes during the scan."""
    def identity(info: os.stat_result) -> tuple[int, ...]:
        return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns

    try:
        # A file may change after traversal. Check the opened descriptor and
        # cap the read itself so a growing file cannot bypass the size limit.
        # Nonblocking open also avoids hanging on a FIFO substituted for a file.
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode):
                return SourceItem(0, path, InputStatus.UNREADABLE, "inventory.not_regular_file")
            if info.st_size > MAX_FILE_SIZE:
                return SourceItem(0, path, InputStatus.UNSUPPORTED, "inventory.too_large", size=info.st_size)
            raw = stream.read(info.st_size + 1)
            if len(raw) > MAX_FILE_SIZE:
                return SourceItem(0, path, InputStatus.UNSUPPORTED, "inventory.too_large", size=len(raw))
            if len(raw) != info.st_size:
                return SourceItem(0, path, InputStatus.UNREADABLE, "inventory.source_changed")
            if identity(info) != identity(os.fstat(stream.fileno())) or identity(info) != identity(path.stat()):
                return SourceItem(0, path, InputStatus.UNREADABLE, "inventory.source_changed")
    except OSError:
        return SourceItem(0, path, InputStatus.UNREADABLE, "inventory.unreadable")
    return raw


def _classify(path: Path, detector: Any, *, contributor: bool = False) -> SourceItem:  # pylint: disable=too-many-return-statements
    from fpdb_3_legacy.anonymize_hh import _decode

    raw = _read_source(path)
    if isinstance(raw, SourceItem):
        return raw
    digest = hashlib.sha256(raw).hexdigest()
    item = SourceItem(0, path, InputStatus.UNSUPPORTED, "inventory.unknown_format", sha256=digest, size=len(raw))
    if contributor:
        # The contributor policy accepts UTF-8 only. Use its decoder during
        # inventory too, so the review never advertises an unprocessable file.
        from .contracts import BatchError
        from .encoding import decode_source

        try:
            text = decode_source(raw)
        except BatchError as error:
            return replace(item, status=InputStatus.UNSUPPORTED, reason=error.code)
    else:
        try:
            text = _decode(raw)[1].replace("\r\n", "\n")
        except ValueError:
            return replace(item, status=InputStatus.UNREADABLE, reason="inventory.undecodable")
    if not text.strip():
        return replace(item, status=InputStatus.EMPTY, reason="inventory.empty")
    if "\0" in text:
        return item
    room, from_the_start = detect_room(detector, text)
    if not room:
        return item
    if room not in CONTRIBUTOR_ROOMS | FIXTURE_ROOMS:
        return replace(item, room=room, reason="inventory.room_untested")
    reason = "" if from_the_start else "inventory.partially_recognised"
    return replace(item, room=room, status=InputStatus.SUPPORTED, reason=reason)


def collect_inputs(
    paths: Iterable[Path], *, exclude: Path | None = None, contributor: bool = False
) -> list[SourceItem]:
    """Every file of the selection, once, in path order.

    Nothing under ``exclude`` (the output or staging folder) is read, and a link
    found inside a folder is followed only if it stays inside the selection.
    ``SUPPORTED`` means at least one profile can process the file.
    """
    roots = sorted(Path(os.path.abspath(path)) for path in paths)
    walk = _Walk(roots, exclude)
    for root in roots:
        walk.visit(root, selected=True)
    detector = _detector() if walk.found else None
    items: list[SourceItem] = []
    contents: set[str] = set()
    for path, reason in sorted(walk.found.items()):
        if reason:
            item = SourceItem(0, path, _STATUS_OF_REASON.get(reason, InputStatus.UNREADABLE), reason)
        else:
            item = _classify(path, detector, contributor=contributor)
        if item.sha256 and item.status not in (InputStatus.EMPTY, InputStatus.UNREADABLE):
            if item.sha256 in contents:
                item = replace(item, status=InputStatus.DUPLICATE, reason="inventory.duplicate_content")
            contents.add(item.sha256)
        items.append(replace(item, ordinal=len(items) + 1))
    return items
