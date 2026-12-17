"""Named, versioned filter presets (#951). Qt-free.

A preset is a name, a scope (cash or tournament), optionally the database it
belongs to, and a population described by canonical ids: no translated labels,
no SQL, no code. Periods are relative presets ("last 7 days"), never dates that
go stale; only a Custom period keeps its two dates.

Stored as one JSON document in ``<general filter_presets>``. A document written
by a newer version, or one that cannot be read, is never overwritten: the
repository refuses to save rather than destroy it.

Writing a preset from a screen merges that screen's edits into the saved
definition instead of replacing it (#1085): a report shows a subset of the
criteria (the graph viewer has no seats control), so replacing the whole
definition silently dropped everything the screen could not show.
"""

from __future__ import annotations

import builtins
import json
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any, Final

from fpdb_3_legacy.filter_model import FilterState, PeriodValue, RangeValue, ReportCapabilities, Scope, Selection
from fpdb_3_legacy.filter_model.definitions import REGISTRY, Kind, definition
from fpdb_3_legacy.filter_model.state import Mode, validate
from fpdb_3_legacy.filter_presentation import format_label, period_label, range_text
from fpdb_3_legacy.i18n import gettext as _

__all__ = [
    "SCHEMA_VERSION",
    "Preset",
    "PresetEdit",
    "PresetError",
    "PresetPreview",
    "PresetRepository",
    "PreviewChange",
    "applicable",
    "criterion_title",
    "decode_state",
    "describe_value",
    "encode_state",
    "merge_criteria",
    "preview_preset",
]

SCHEMA_VERSION: Final = 1
MAX_NAME_LENGTH: Final = 60

# Criteria that describe the population; display options (grouping, series) are not saved.
_SAVED = {d.id: d for d in REGISTRY if not d.display_option and d.kind is not Kind.CARDS}

# version n -> function turning a version-n document into version n+1.
_MIGRATIONS: dict[int, Callable[[dict[str, Any]], dict[str, Any]]] = {}


class PresetError(ValueError):
    """A preset operation that cannot be done; the message is meant for the user."""


@dataclass(frozen=True)
class Preset:
    id: str
    name: str
    scope: Scope
    criteria: Mapping[str, Any]  # JSON-ready, see encode_state
    database: str | None = None


@dataclass(frozen=True)
class PresetEdit:
    """What one report's sidebar offers to a saved preset (#1085).

    ``state`` holds the criteria that screen shows, so those are the ones the
    user can have edited: an update replaces exactly them. ``options`` gives the
    values each multi-value criterion offers there, which a subset needs to tell
    a value the user unchecked from one this report never shows. ``labels`` names
    those values the way the screen words them, so a preview of a preset can be
    read before it is applied instead of showing canonical ids (#1089).
    """

    state: FilterState
    options: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    labels: Mapping[str, Mapping[str, str]] = field(default_factory=dict)


def encode_state(state: FilterState) -> dict[str, Any]:
    """The JSON-ready form of the saved criteria of ``state``."""
    out: dict[str, Any] = {}
    for key, value in state.as_dict().items():
        if key not in _SAVED:
            continue
        if isinstance(value, Selection):
            out[key] = {"mode": value.mode.value, "values": list(value.values)}
        elif isinstance(value, RangeValue):
            out[key] = {"low": value.low, "high": value.high}
        elif isinstance(value, PeriodValue):
            out[key] = {"preset": value.preset, "start": value.start, "end": value.end}
        else:
            out[key] = value
    return out


def decode_state(criteria: Mapping[str, Any]) -> tuple[FilterState, list[str]]:
    """A state from saved criteria, plus what could not be read (unknown or invalid criteria)."""
    values: dict[str, Any] = {}
    problems: list[str] = []
    for key, raw in criteria.items():
        definition = _SAVED.get(key)
        try:
            if definition is None:
                raise ValueError("unknown criterion")
            value = _decode(definition.kind, raw)
            validate(definition, value)
        except (ValueError, TypeError, KeyError) as exc:
            problems.append(f"{key}: {exc}")
            continue
        values[key] = value
    return FilterState.of(values), problems


def _decode(kind: Kind, raw: Any) -> Any:
    if kind in (Kind.MULTI, Kind.RANGE, Kind.PERIOD) and not isinstance(raw, Mapping):
        # A hand-edited or damaged document: refuse it as a criterion, never as a crash.
        raise ValueError("expected an object")
    if kind is Kind.MULTI:
        mode = Mode(raw["mode"])
        items = raw.get("values", [])
        if not isinstance(items, list) or not all(isinstance(i, str) for i in items):
            raise ValueError("values must be a list of text")
        if mode is Mode.SUBSET:
            return Selection.subset(items)
        return Selection(mode)
    if kind is Kind.RANGE:
        low, high = raw.get("low"), raw.get("high")
        if not all(v is None or (isinstance(v, int) and not isinstance(v, bool)) for v in (low, high)):
            raise ValueError("range bounds must be whole numbers")
        return RangeValue(low, high)
    if kind is Kind.PERIOD:
        return PeriodValue(raw["preset"], raw.get("start"), raw.get("end"))
    if raw is not None and not isinstance(raw, str):
        raise ValueError("expected text")
    return raw


def applicable(preset: Preset, caps: ReportCapabilities) -> bool:
    """A preset only applies to a report that reads its scope."""
    return preset.scope in caps.scopes


def criterion_title(criterion: str) -> str:
    """The name a criterion is shown under, for a message that has to name it."""
    try:
        return _(definition(criterion).label)
    except KeyError:
        return criterion


def merge_criteria(saved: Mapping[str, Any], edit: PresetEdit | FilterState) -> dict[str, Any]:
    """The saved criteria with one report's edits merged in (#1085).

    A criterion the screen does not show keeps its saved value, whatever it
    holds: this report has no control for it, so the user cannot have edited or
    removed it, and writing the definition from this screen alone would drop
    part of the preset. One the screen does show takes the value the user sees
    there, an intentional All or None included -- that is how a preset is
    widened or cleared -- except for a subset's values this report does not
    offer: they are not on screen to be unchecked, so they stay selected.

    A bare :class:`FilterState` is an edit whose report shows every criterion it
    names but whose offered values are unknown: hidden subset values are then
    not preserved, which is what a caller that has no widgets to ask gets.
    """
    if not isinstance(edit, PresetEdit):
        edit = PresetEdit(edit)
    merged: dict[str, Any] = dict(saved)
    for criterion, value in encode_state(edit.state).items():
        offered = edit.options.get(criterion)
        if offered is None:
            merged[criterion] = value
        else:
            merged[criterion] = _merge_selection(saved.get(criterion), value, offered)
    return merged


def _merge_selection(saved: Any, captured: Any, offered: Iterable[str]) -> Any:
    """A captured multi-value criterion, keeping the saved values this report does not offer."""
    if not isinstance(captured, Mapping) or captured.get("mode") != Mode.SUBSET.value:
        # ALL and NONE are whole values the user chose on a screen that shows this
        # criterion: ALL already covers values this report does not offer.
        return captured
    shown = set(offered)
    hidden = [value for value in _saved_subset(saved) if value not in shown]
    if not hidden:
        return captured
    values = list(dict.fromkeys([*captured.get("values", []), *hidden]))
    return {"mode": Mode.SUBSET.value, "values": values}


def _saved_subset(saved: Any) -> list[str]:
    """The values of a saved selection, or nothing when it is not a readable subset."""
    if not isinstance(saved, Mapping) or saved.get("mode") != Mode.SUBSET.value:
        return []
    values = saved.get("values")
    if not isinstance(values, list) or not all(isinstance(value, str) for value in values):
        return []
    return list(values)


@dataclass(frozen=True)
class PreviewChange:
    """One criterion a preset would change, and what the screen would show instead."""

    criterion: str
    title: str
    value: str  # what applying it would set, in the words of the screen


@dataclass(frozen=True)
class PresetPreview:  # pylint: disable=too-many-instance-attributes
    """What choosing a preset would do to the screen it is chosen on (#1089).

    Choosing a preset is an edit, and nothing is queried while it is only an
    edit (#1087): this is what that edit would consist of, worked out before it
    is made, so a field the report has no control for, a value the database no
    longer offers and a criterion that already holds the saved value are all
    visible first. ``state`` is what applying it would set, so a caller applies
    exactly what it showed.
    """

    preset_id: str
    name: str
    state: FilterState
    changes: tuple[PreviewChange, ...] = ()
    unchanged: tuple[str, ...] = ()  # already what the preset asks for: no visible change
    unsupported: tuple[str, ...] = ()  # this report has no control for them
    unavailable: tuple[tuple[str, tuple[str, ...]], ...] = ()  # saved values no longer offered
    unreadable: tuple[str, ...] = ()  # saved criteria that could not be read at all

    @property
    def partial(self) -> bool:
        """True when the preset cannot be applied exactly as it was saved.

        This is the case the user had to discover after selecting it: a preset
        that holds a seats range on the Graph Viewer, which has no seats control.
        """
        return bool(self.unsupported or self.unavailable or self.unreadable)

    def summary_text(self) -> str:
        """One line: what changes, and everything that will not follow it."""
        if not self.changes and not self.partial:
            # Every criterion is readable, shown and already at the saved value: a list
            # of the criteria it agrees with says less than the one thing that matters.
            return _("Nothing would change: this screen already holds this preset.")
        parts: list[str] = []
        if self.changes:
            parts.append(_("Will apply: {names}").format(names=", ".join(c.title for c in self.changes)))
        if self.unchanged:
            parts.append(_("Already as saved: {names}").format(names=", ".join(self.unchanged)))
        if self.unsupported:
            parts.append(_("Not available in this report: {names}").format(names=", ".join(self.unsupported)))
        if self.unavailable:
            lost = sum(len(values) for _title, values in self.unavailable)
            parts.append(_("{n} saved values are no longer offered").format(n=lost))
        if self.unreadable:
            parts.append(_("{n} saved criteria could not be read").format(n=len(self.unreadable)))
        return " · ".join(parts)

    def detail_text(self) -> str:
        """The same thing, one criterion per line: the detail a preview expands into."""
        lines: list[str] = []
        if self.changes:
            lines.append(_("Will apply: {names}").format(names=", ".join(c.title for c in self.changes)))
            lines += [f"  {change.title}: {change.value}" for change in self.changes]
        if self.unchanged:
            lines.append(_("Already as saved: {names}").format(names=", ".join(self.unchanged)))
        if self.unsupported:
            lines.append(_("Not available in this report: {names}").format(names=", ".join(self.unsupported)))
        if self.unavailable:
            lost = sum(len(values) for _title, values in self.unavailable)
            lines.append(_("{n} saved values are no longer offered").format(n=lost))
            lines += [f"  {title}: {', '.join(values)}" for title, values in self.unavailable]
        if self.unreadable:
            lines.append(_("{n} saved criteria could not be read").format(n=len(self.unreadable)))
            lines += [f"  {problem}" for problem in self.unreadable]
        return "\n".join(lines)


def describe_value(criterion: str, value: Any, labels: Mapping[str, str] | None = None) -> str:
    """One saved value in words: a label, a count, a span or a period (#1089).

    ``labels`` are the names the screen gives its values; a saved value the screen
    does not offer keeps its canonical id rather than disappearing from a preview.
    """
    if isinstance(value, Selection):
        return _describe_selection(value, labels)
    if isinstance(value, RangeValue):
        return range_text(value.low, value.high)
    if isinstance(value, PeriodValue):
        return period_label(value.preset)
    if criterion == "tourney_format":
        return format_label(value if isinstance(value, str) else None)
    return str(value)


def _describe_selection(value: Selection, labels: Mapping[str, str] | None) -> str:
    """How many values, and which one: All, None, the one label or a count."""
    if value.mode is Mode.ALL:
        return _("All")
    if value.mode is Mode.NONE:
        return _("None")
    named = [labels.get(item, item) for item in value.values] if labels else list(value.values)
    return named[0] if len(named) == 1 else _("{n} selected").format(n=len(named))


def preview_preset(preset: Preset, edit: PresetEdit | FilterState) -> PresetPreview:
    """What applying ``preset`` on a screen showing ``edit`` would do (#1089).

    Nothing is written and nothing is queried: this reads a saved definition and
    compares it with what the screen holds, which is what lets the selector say
    which fields it cannot honour before the user presses the report's button.
    """
    screen = edit if isinstance(edit, PresetEdit) else PresetEdit(edit)
    state, unreadable = decode_state(preset.criteria)
    shown = set(screen.state.as_dict()) | set(screen.options)
    changes: list[PreviewChange] = []
    unchanged: list[str] = []
    unsupported: list[str] = []
    unavailable: list[tuple[str, tuple[str, ...]]] = []
    for criterion, value in state.as_dict().items():
        title = criterion_title(criterion)
        if criterion not in shown:
            unsupported.append(title)
            continue
        lost = _values_no_longer_offered(value, screen.options.get(criterion))
        if lost:
            unavailable.append((title, lost))
        if screen.state.get(criterion) == value:
            unchanged.append(title)
        else:
            changes.append(
                PreviewChange(criterion, title, describe_value(criterion, value, screen.labels.get(criterion)))
            )
    return PresetPreview(
        preset.id,
        preset.name,
        state,
        tuple(changes),
        tuple(unchanged),
        tuple(unsupported),
        tuple(unavailable),
        tuple(unreadable),
    )


def _values_no_longer_offered(value: Any, offered: tuple[str, ...] | None) -> tuple[str, ...]:
    """A saved subset's values this report does not offer; already-offered ones are its options."""
    if not isinstance(value, Selection) or value.mode is not Mode.SUBSET:
        return ()
    if offered is None:
        return ()
    available = set(offered)
    return tuple(item for item in value.values if item not in available)


class PresetRepository:
    """Presets stored through ``read`` / ``write`` (one JSON string), for one database."""

    def __init__(
        self,
        read: Callable[[], str | None],
        write: Callable[[str | None], None],
        database: str | None = None,
    ) -> None:
        self._read = read
        self._write = write
        self.database = database

    # -- reading -------------------------------------------------------
    def list(self, scope: Scope | None = None) -> builtins.list[Preset]:
        presets, _blocked = self._load()
        shown = [p for p in presets if p.database in (None, self.database) and (scope is None or p.scope is scope)]
        return sorted(shown, key=lambda p: p.name.casefold())

    def get(self, preset_id: str) -> Preset | None:
        return next((p for p in self.list() if p.id == preset_id), None)

    # -- writing -------------------------------------------------------
    def save(self, name: str, scope: Scope, edit: PresetEdit | FilterState, *, overwrite: bool = False) -> Preset:
        """Store the screen's filters under ``name``, merging into a preset it replaces.

        Replacing a preset of the same name keeps its id, its database and every
        criterion this screen does not show (#1085).
        """
        name = self._clean(name)
        presets, _ = self._writable()
        existing = self._same_name(presets, name, scope)
        if existing is not None and not overwrite:
            raise PresetError(f"A preset named '{existing.name}' already exists.")
        preset = Preset(
            existing.id if existing else uuid.uuid4().hex[:12],
            name,
            scope,
            merge_criteria(existing.criteria if existing else {}, edit),
            existing.database if existing else self.database,
        )
        self._store([p for p in presets if existing is None or p.id != existing.id] + [preset])
        return preset

    def update(self, preset_id: str, edit: PresetEdit | FilterState) -> Preset:
        """Write the screen's edits into a preset, keeping what that screen cannot show.

        The id, the name, the scope, the database and the saved criteria this
        report has no control for are left as they are (#1085).
        """
        presets, _ = self._writable()
        current = self._find(presets, preset_id)
        updated = replace(current, criteria=merge_criteria(current.criteria, edit))
        self._store([updated if p.id == preset_id else p for p in presets])
        return updated

    def rename(self, preset_id: str, name: str) -> Preset:
        name = self._clean(name)
        presets, _ = self._writable()
        current = self._find(presets, preset_id)
        clash = self._same_name(presets, name, current.scope)
        if clash is not None and clash.id != preset_id:
            raise PresetError(f"A preset named '{clash.name}' already exists.")
        renamed = replace(current, name=name)
        self._store([renamed if p.id == preset_id else p for p in presets])
        return renamed

    def duplicate(self, preset_id: str) -> Preset:
        presets, _ = self._writable()
        current = self._find(presets, preset_id)
        base, number = f"{current.name} (copy)"[:MAX_NAME_LENGTH], 1
        name = base
        while self._same_name(presets, name, current.scope) is not None:
            number += 1
            name = f"{current.name[: MAX_NAME_LENGTH - 10]} (copy {number})"
        copy = replace(current, id=uuid.uuid4().hex[:12], name=name)
        self._store([*presets, copy])
        return copy

    def delete(self, preset_id: str) -> None:
        presets, _ = self._writable()
        self._find(presets, preset_id)
        self._store([p for p in presets if p.id != preset_id])

    # -- internals -----------------------------------------------------
    @staticmethod
    def _clean(name: str) -> str:
        name = " ".join(name.split())
        if not name:
            raise PresetError("A preset needs a name.")
        if len(name) > MAX_NAME_LENGTH:
            raise PresetError(f"A preset name has at most {MAX_NAME_LENGTH} characters.")
        return name

    def _same_name(self, presets: builtins.list[Preset], name: str, scope: Scope) -> Preset | None:
        return next(
            (
                p
                for p in presets
                if p.scope is scope and p.database in (None, self.database) and p.name.casefold() == name.casefold()
            ),
            None,
        )

    @staticmethod
    def _find(presets: builtins.list[Preset], preset_id: str) -> Preset:
        found = next((p for p in presets if p.id == preset_id), None)
        if found is None:
            raise PresetError("That preset no longer exists.")
        return found

    def _writable(self) -> tuple[builtins.list[Preset], str | None]:
        presets, blocked = self._load()
        if blocked:
            raise PresetError(blocked)
        return presets, None

    def _store(self, presets: builtins.list[Preset]) -> None:
        document = {
            "version": SCHEMA_VERSION,
            "presets": [
                {
                    "id": p.id,
                    "name": p.name,
                    "scope": p.scope.value,
                    "database": p.database,
                    "criteria": dict(p.criteria),
                }
                for p in presets
            ],
        }
        payload = json.dumps(document, separators=(",", ":"), sort_keys=True)
        try:
            self._write(payload)
        except Exception as exc:  # noqa: BLE001 - the store is the settings file: any failure is the user's to see
            # Nothing was written: the document a failed write leaves behind is the one
            # that was there, so the preset the caller asked for simply did not happen.
            raise PresetError("The presets could not be saved; they are left as they were.") from exc

    def _load(self) -> tuple[builtins.list[Preset], str | None]:
        """The stored presets, and why saving is refused (None when it is safe)."""
        raw = self._read()
        if not raw:
            return [], None
        try:
            document = json.loads(raw)
            version = int(document["version"])
        except (ValueError, TypeError, KeyError):
            return [], "The saved presets could not be read; they are left untouched."
        if version > SCHEMA_VERSION:
            return [], "The saved presets were written by a newer version; they are left untouched."
        try:
            while version < SCHEMA_VERSION:
                document = _MIGRATIONS[version](document)
                version += 1
            return [self._preset(item) for item in document["presets"]], None
        except (KeyError, ValueError, TypeError):
            return [], "The saved presets could not be read; they are left untouched."

    @staticmethod
    def _preset(item: Mapping[str, Any]) -> Preset:
        criteria = item["criteria"]
        if not isinstance(criteria, dict):
            raise ValueError("criteria")
        database = item.get("database")
        return Preset(str(item["id"]), str(item["name"]), Scope(item["scope"]), criteria, database)


__all__ += ["MAX_NAME_LENGTH"]
