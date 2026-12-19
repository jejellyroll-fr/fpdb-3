"""Resolve a stat identifier to its glossary page in the Help reader (#1137).

The HUD draws a stat under its abbreviation, the reports name their columns
with the legacy XML titles, and the HUD Preferences editor lists the code
identifiers -- three vocabularies for the same measures. This module is the one
place that maps any of them to the reviewed documentation of the stat: the
generated HUD Stats Guide (``docs/hud-stats-guide.md``), whose data
(``stats_guide_data.GUIDE``) is produced from the code by
``tools/gen_stats_guide.py``. Nothing here recomputes a statistic or rewords a
formula: the guide data is read exactly as it is.

Aliases -- an entry whose ``alias_of`` names another stat, like ``wwsf`` for
``WMsF`` -- resolve to the canonical stat's page, so two names never lead to
two pages. An identifier several canonical stats share (the HUD abbreviation
``v`` belongs to ``vpip`` and ``bbstack``) is answered *ambiguous* with the
candidates named, never silently resolved to one of them; an identifier nothing
knows is answered *unknown*. Both are normal answers, not errors: a column
header that is not a stat simply has no glossary page.

Resolution tries, in order: an origin-qualified catalogue key
(``"<origin>:<name>"``, which separates a classic stat from the analytics
definition that shares its name), the code identifier case-sensitively, the
code identifier case-folded, and finally the secondary forms (HUD abbreviation,
detailed HUD text, guide title, legacy XML titles). A code identifier always
wins over display text that reads the same.

The module is Qt-free and reads no configuration and no database, so asking for
a stat's documentation can never modify a HUD profile or touch a player's
history. The reader anchor is taken from the guide document itself through
``help_index.sections_of`` -- the single slug rule #1129 validates -- so an
anchor this module answers is an anchor the reader can scroll to. A build that
carries no guide document answers no anchor, and a name several headings carry
answers none either, rather than a guessed slug.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from fpdb_3_legacy import help_index, help_manifest, help_topics
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.stats_guide_data import GUIDE

#: The help topic the glossary page is registered under (help_topics.TOPICS).
GLOSSARY_TOPIC: Final = "hud-stats"

#: The generated document every resolved identifier points into.
GLOSSARY_FILENAME: Final = "hud-stats-guide.md"

RESOLVED: Final = "resolved"
AMBIGUOUS: Final = "ambiguous"
UNKNOWN: Final = "unknown"

#: The catalogue origins (:mod:`stat_catalog`) and the guide origins they name.
_ORIGIN_ALIASES: Final = {"classic": "native", "native": "native", "registry": "registry", "analytics": "analytics"}

#: The code identifier a generated heading carries in backticks (gen_stats_guide).
_HEADING_NAME = re.compile(r"`([^`]+)`")


@dataclass(frozen=True)
class Lookup:
    """The answer to "which glossary page does this identifier name".

    ``kind`` is one of :data:`RESOLVED`, :data:`AMBIGUOUS`, :data:`UNKNOWN`.
    A resolved answer carries the canonical code identifier (``name``), the
    guide's title for the stat and the section ``anchor`` inside the glossary
    document (``""`` when no single heading can be pointed at). An ambiguous
    answer names the canonical stats that share the identifier in
    ``candidates``; an unknown one names nothing.
    """

    kind: str
    identifier: str
    name: str = ""
    title: str = ""
    anchor: str = ""
    candidates: tuple[str, ...] = field(default_factory=tuple)


def _normalize(identifier: object) -> str:
    """The comparison form of an identifier: trimmed and case-folded."""
    return str(identifier or "").strip().casefold()


_BY_NAME: dict[str, list[dict]] | None = None


def _entries_by_name() -> dict[str, list[dict]]:
    """The guide entries grouped by code identifier, built once."""
    global _BY_NAME  # pylint: disable=global-statement
    if _BY_NAME is None:
        _BY_NAME = {}
        for entry in GUIDE["stats"]:
            _BY_NAME.setdefault(str(entry["name"]), []).append(entry)
    return _BY_NAME


def _canonical_name(entry: dict, by_name: dict[str, list[dict]]) -> str:
    """The name of the stat *entry* truly documents, following ``alias_of``.

    A chain that cycles or names a stat the guide does not carry stops at the
    last name reached: the guide's own data is the boundary of what can be
    answered, and a broken alias must not send the resolver into a loop.
    """
    name = str(entry["name"])
    seen = {name}
    current = entry
    while current.get("alias_of"):
        target = str(current["alias_of"])
        if target in seen or target not in by_name:
            break
        seen.add(target)
        name = target
        current = by_name[target][0]
    return name


_Indexes = tuple[
    dict[tuple[str, str], dict],
    dict[tuple[str, str], list[dict]],
    dict[str, set[str]],
    dict[str, set[str]],
    dict[str, set[str]],
    dict[str, dict],
]


def _build_indexes() -> _Indexes:
    """Map identifier forms to the canonical stats that answer to them.

    Each entry contributes its own forms but lands on its canonical stat, so an
    alias's names open its canonical stat's page. The origin-qualified index
    keeps one entry per ``(origin, name)`` -- the pair the catalogue itself
    uses as its key, because a classic stat and an analytics definition may
    share a name and mean two different things -- keyed by the *exact* name:
    ``BBper100`` and ``bbper100`` are different stats, and folding the key
    would let the later entry overwrite the earlier one. A folded index beside
    it answers a wrongly-cased qualified key when exactly one entry matches.
    The report column aliases of ``GUIDE["ring_columns"]`` join the secondary
    forms through their ``hud_stat``, so right-clicking the continuation-bet
    column (alias ``conbet``) offers the CBet page.
    """
    by_name = _entries_by_name()
    qualified: dict[tuple[str, str], dict] = {}
    qualified_folded: dict[tuple[str, str], list[dict]] = {}
    exact_names: dict[str, set[str]] = {}
    names: dict[str, set[str]] = {}
    forms: dict[str, set[str]] = {}
    canonical_entries: dict[str, dict] = {}
    for entry in GUIDE["stats"]:
        canonical = _canonical_name(entry, by_name)
        canonical_entries.setdefault(canonical, by_name[canonical][0])
        origin = str(entry.get("origin") or "")
        name = str(entry.get("name") or "")
        qualified[(origin, name)] = entry
        qualified_folded.setdefault((origin, _normalize(name)), []).append(entry)
        exact_names.setdefault(name, set()).add(canonical)
        name_key = _normalize(name)
        if name_key:
            names.setdefault(name_key, set()).add(canonical)
        secondary = [
            entry.get("abbr"),
            entry.get("detail_label"),
            entry.get("title"),
            *(entry.get("xml_titles") or []),
        ]
        for form in secondary:
            key = _normalize(form)
            if key:
                forms.setdefault(key, set()).add(canonical)
    for row in GUIDE.get("ring_columns", []):
        hud_stat = str(row.get("hud_stat") or "")
        if not hud_stat or hud_stat not in by_name:
            continue
        canonical = _canonical_name(by_name[hud_stat][0], by_name)
        key = _normalize(row.get("col_name"))
        if key:
            forms.setdefault(key, set()).add(canonical)
    return qualified, qualified_folded, exact_names, names, forms, canonical_entries


_INDEXES: _Indexes | None = None


def _indexes() -> _Indexes:
    global _INDEXES  # pylint: disable=global-statement
    if _INDEXES is None:
        _INDEXES = _build_indexes()
    return _INDEXES


_ANCHORS: dict[str, str] | None = None


def _glossary_path() -> Path:
    """The document the reader would show for the glossary topic (#1137).

    Packaged builds carry the guides in the staged help bundle, not in the
    source checkout's ``docs/``, so the path comes from the same bundle
    discovery the reader uses; a source checkout (or a build with no bundle)
    falls back to ``help_topics.DOCS_DIR``.
    """
    resolver = help_manifest.BundleResolver()
    if resolver.found:
        resolution = resolver.resolve_topic(GLOSSARY_TOPIC)
        if resolution is not None and resolution.document is not None:
            return resolution.document
        if resolver.docs_dir is not None:
            return resolver.docs_dir / GLOSSARY_FILENAME
    return help_topics.DOCS_DIR / GLOSSARY_FILENAME


def _anchors() -> dict[str, str]:
    """The section anchor of each canonical stat, read off the guide document.

    The generator writes one ``### <title> — `<name>` `` heading per entry, so
    the section whose heading names the code identifier in backticks is the
    stat's page. A name several headings carry (a classic stat and an analytics
    definition sharing it) answers no anchor: opening the guide without
    scrolling is honest where scrolling to the wrong section would not be.
    """
    global _ANCHORS  # pylint: disable=global-statement
    if _ANCHORS is None:
        _ANCHORS = {}
        _, _, _, _, _, canonical = _indexes()
        path = _glossary_path()
        seen: dict[str, int] = {}
        for section in help_index.sections_of(path):
            headings = _HEADING_NAME.findall(section.title)
            if not headings:
                continue
            name = headings[-1]
            if name not in canonical:
                continue
            seen[name] = seen.get(name, 0) + 1
            if seen[name] == 1:
                _ANCHORS[name] = section.anchor
            else:
                _ANCHORS.pop(name, None)
    return _ANCHORS


def _resolved(name: str, canonical: dict[str, dict], identifier: str) -> Lookup:
    entry = canonical[name]
    return Lookup(
        kind=RESOLVED,
        identifier=identifier,
        name=name,
        title=str(entry.get("title") or name),
        anchor=_anchors().get(name, ""),
    )


def lookup(identifier: object) -> Lookup:
    """Resolve *identifier* to its glossary page, honestly.

    Any identifier form the guide carries is accepted -- origin-qualified
    catalogue key, code identifier (in any letter case), HUD abbreviation,
    detailed HUD text, guide title, legacy XML title. The answer is
    :data:`RESOLVED` with the canonical stat and its section anchor,
    :data:`AMBIGUOUS` with the candidates when several canonical stats share
    the identifier, or :data:`UNKNOWN` when nothing carries it.
    """
    text = str(identifier or "").strip()
    key = _normalize(text)
    if not key:
        return Lookup(kind=UNKNOWN, identifier=key)
    qualified, qualified_folded, exact_names, names, forms, canonical = _indexes()

    # 1. An origin-qualified catalogue key names one entry exactly; a
    #    wrongly-cased name still answers when exactly one entry of that
    #    origin folds to it, and stays ambiguous when several do.
    if ":" in text:
        origin_part, _, name_part = text.partition(":")
        origin = _ORIGIN_ALIASES.get(_normalize(origin_part))
        if origin is not None:
            entry = qualified.get((origin, name_part))
            if entry is None:
                folded = qualified_folded.get((origin, _normalize(name_part)), [])
                if len(folded) != 1:
                    kind = UNKNOWN if not folded else AMBIGUOUS
                    candidates = tuple(sorted({_canonical_name(e, _entries_by_name()) for e in folded}))
                    return Lookup(kind=kind, identifier=key, candidates=candidates)
                entry = folded[0]
            return _resolved(_canonical_name(entry, _entries_by_name()), canonical, key)

    # 2. A code identifier wins over any display text that reads the same,
    #    case-sensitively first (BBper100 and bbper100 are different stats),
    #    then the secondary forms, where a shared form stays ambiguous.
    matched: set[str] | None = None
    for index in (exact_names, names, forms):
        matched = index.get(text if index is exact_names else key)
        if matched:
            break
    if not matched or len(matched) > 1:
        kind = UNKNOWN if not matched else AMBIGUOUS
        return Lookup(kind=kind, identifier=key, candidates=tuple(sorted(matched or ())))
    return _resolved(next(iter(matched)), canonical, key)


def explain(result: Lookup) -> str:
    """The human-readable reason a lookup opened nothing, translated at call time.

    A resolved lookup explains nothing (``""``); the ambiguous and unknown
    answers say what happened and what would refine it, so a screen can show
    the reason instead of failing silently.
    """
    if result.kind == AMBIGUOUS:
        candidates = ", ".join(f"`{name}`" for name in result.candidates)
        return _("“{identifier}” names several stats: {candidates}. Use the code identifier to open one page.").format(
            identifier=result.identifier, candidates=candidates
        )
    if result.kind == UNKNOWN:
        return _("No glossary page knows the stat “{identifier}”.").format(identifier=result.identifier)
    return ""


__all__ = [
    "AMBIGUOUS",
    "GLOSSARY_FILENAME",
    "GLOSSARY_TOPIC",
    "Lookup",
    "RESOLVED",
    "UNKNOWN",
    "explain",
    "lookup",
]
