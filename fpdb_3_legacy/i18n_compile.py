"""Compile fpdb's gettext catalogs from ``fpdb-<lang>.po`` to ``.mo`` on demand.

fpdb ships translations as flat ``locale/fpdb-<lang>.po`` files, but gettext
loads them from ``locale/<lang>/LC_MESSAGES/fpdb.mo``. The ``.mo`` are build
artifacts (git-ignored), so this module compiles them — with no external
dependency (no msgfmt binary, no babel/polib) — either from the CLI wrapper in
``tools/compile_translations.py`` or lazily at startup via :func:`ensure_compiled`.
"""

from __future__ import annotations

import array
import re
import struct
from dataclasses import dataclass
from pathlib import Path

DOMAIN = "fpdb"

_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", '"': '"', "\\": "\\", "0": "\0"}
_LINE = re.compile(r'^\s*(msgid|msgstr|msgid_plural)\s+"(.*)"\s*$')
_CONT = re.compile(r'^\s*"(.*)"\s*$')


def _unescape(text: str) -> str:
    """Turn a .po quoted-string body into its real value."""
    out: list[str] = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "\\" and i + 1 < len(text):
            out.append(_ESCAPES.get(text[i + 1], text[i + 1]))
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


@dataclass(frozen=True)
class PoEntry:
    """One active entry of a .po file; obsolete (``#~``) entries are not read."""

    msgid: str
    msgstr: str
    fuzzy: bool = False
    plural: bool = False


def _is_fuzzy_flag(line: str) -> bool:
    """A ``#, fuzzy, python-format`` flags line that includes fuzzy."""
    return line.startswith("#,") and "fuzzy" in line[2:].replace(" ", "").split(",")


def _pending_fuzzy(line: str, flagged_fuzzy: bool) -> bool:
    """An obsolete entry consumes its flags without affecting the next entry."""
    if line.startswith("#~"):
        return False
    return flagged_fuzzy or _is_fuzzy_flag(line)


def read_entries(path: Path) -> list[PoEntry]:
    """Every active entry of a .po or .pot file, the header (msgid "") included."""
    entries: list[PoEntry] = []
    key = val = None
    target = None  # which buffer continuation lines append to
    fuzzy = plural = flagged_fuzzy = False

    def flush() -> None:
        if key is not None:
            entries.append(PoEntry(key, val or "", fuzzy, plural))

    with path.open(encoding="utf-8") as handle:
        for raw in handle:
            line = raw.rstrip("\n")
            if line.startswith("#") or not line.strip():
                flagged_fuzzy = _pending_fuzzy(line, flagged_fuzzy)
                continue
            match = _LINE.match(line)
            if match:
                kind, body = match.group(1), _unescape(match.group(2))
                if kind == "msgid":
                    flush()
                    key, val, target, plural = body, None, "id", False
                    fuzzy, flagged_fuzzy = flagged_fuzzy, False
                elif kind == "msgid_plural":
                    plural = True  # plural entries are ignored for now
                    target = None
                else:  # msgstr
                    val, target = body, "str"
                continue
            cont = _CONT.match(line)
            if cont and target == "id" and key is not None:
                key += _unescape(cont.group(1))
            elif cont and target == "str" and val is not None:
                val += _unescape(cont.group(1))
    flush()
    return entries


def parse_po(path: Path) -> dict[str, str]:
    """Parse a .po file into a ``{msgid: msgstr}`` map of what gettext should show.

    Like GNU msgfmt, an empty translation is left out, so gettext falls back to
    the source string instead of an empty label, and so is a fuzzy one: msgmerge
    marks a guess from a similar string fuzzy until a translator checks it
    (#444). The header entry (msgid "") is kept for its charset. Plurals are
    ignored.
    """
    return {
        entry.msgid: entry.msgstr
        for entry in read_entries(path)
        if entry.msgstr and not entry.fuzzy and not entry.plural
    }


def completion(path: Path) -> tuple[int, int]:
    """``(translated, total)`` messages of a catalogue, as gettext would show them."""
    messages = [entry for entry in read_entries(path) if entry.msgid and not entry.plural]
    translated = sum(1 for entry in messages if entry.msgstr and not entry.fuzzy)
    return translated, len(messages)


def generate_mo(messages: dict[str, str]) -> bytes:
    """Serialise ``messages`` into the little-endian gettext .mo binary format."""
    keys = sorted(messages.keys())
    offsets = []
    ids = strs = b""
    for key in keys:
        msgid = key.encode("utf-8")
        msgstr = messages[key].encode("utf-8")
        offsets.append((len(ids), len(msgid), len(strs), len(msgstr)))
        ids += msgid + b"\x00"
        strs += msgstr + b"\x00"

    keystart = 7 * 4 + 16 * len(keys)
    valuestart = keystart + len(ids)
    koffsets: list[int] = []
    voffsets: list[int] = []
    for o1, l1, o2, l2 in offsets:
        koffsets += [l1, o1 + keystart]
        voffsets += [l2, o2 + valuestart]

    output = struct.pack(
        "Iiiiiii",
        0x950412DE,  # magic
        0,  # version
        len(keys),  # number of entries
        7 * 4,  # start of key index
        7 * 4 + len(keys) * 8,  # start of value index
        0,
        0,  # size/offset of hash table (unused)
    )
    output += array.array("i", koffsets + voffsets).tobytes()
    output += ids
    output += strs
    return output


def available_locales(locale_dir: Path) -> list[str]:
    """Language codes with a ``fpdb-<lang>.po`` file in ``locale_dir``."""
    return sorted(p.stem[len(DOMAIN) + 1 :] for p in locale_dir.glob(f"{DOMAIN}-*.po"))


def compile_locale(locale_dir: Path, lang: str) -> Path:
    """Compile ``fpdb-<lang>.po`` -> ``<lang>/LC_MESSAGES/fpdb.mo``; return the .mo path."""
    po_path = locale_dir / f"{DOMAIN}-{lang}.po"
    mo_dir = locale_dir / lang / "LC_MESSAGES"
    mo_dir.mkdir(parents=True, exist_ok=True)
    mo_path = mo_dir / f"{DOMAIN}.mo"
    mo_path.write_bytes(generate_mo(parse_po(po_path)))
    return mo_path


def ensure_compiled(locale_dir: Path, langs: list[str] | None = None) -> list[str]:
    """Compile catalogs whose .mo is missing or older than its .po.

    Idempotent and cheap on repeat runs (an up-to-date .mo is skipped), so it is
    safe to call at startup. Returns the list of languages actually (re)compiled.
    Compilation failures are swallowed per-language: a broken catalog must never
    stop the app from launching.
    """
    locale_dir = Path(locale_dir)
    if not locale_dir.is_dir():
        return []
    # Rebuild when the .po changed OR when this compiler changed (so a fix to the
    # compilation itself invalidates .mo files produced by an older version).
    compiler_mtime = Path(__file__).stat().st_mtime
    targets = langs if langs is not None else available_locales(locale_dir)
    recompiled: list[str] = []
    for lang in targets:
        po_path = locale_dir / f"{DOMAIN}-{lang}.po"
        if not po_path.exists():
            continue
        mo_path = locale_dir / lang / "LC_MESSAGES" / f"{DOMAIN}.mo"
        source_mtime = max(po_path.stat().st_mtime, compiler_mtime)
        if mo_path.exists() and mo_path.stat().st_mtime >= source_mtime:
            continue  # already up to date
        try:
            compile_locale(locale_dir, lang)
            recompiled.append(lang)
        except Exception:  # noqa: BLE001, S112 - a bad catalog must not block startup
            continue
    return recompiled
