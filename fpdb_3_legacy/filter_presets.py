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
from fpdb_3_legacy.i18n import gettext as _

__all__ = [
    "SCHEMA_VERSION",
    "Preset",
    "PresetEdit",
    "PresetError",
    "PresetRepository",
    "applicable",
    "criterion_title",
    "decode_state",
    "encode_state",
    "merge_criteria",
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
    a value the user unchecked from one this report never shows.
    """

    state: FilterState
    options: Mapping[str, tuple[str, ...]] = field(default_factory=dict)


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
