"""Local Study Explorer shortcuts. These records are never portable layouts."""

from __future__ import annotations

import json
import os
import re
import tempfile
from collections.abc import Collection
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from .Configuration import CONFIG_PATH
from .research_export_manifest import content_hash
from .research_study_layouts import (
    LayoutPanel,
    StudyLayout,
    _definition_reference,
    encode_layout,
    layout_context_filters,
)

if TYPE_CHECKING:
    from .research_studies import StudyRegistry
    from .research_study_layouts import StudyLayoutStore


@dataclass(frozen=True)
class StudyShortcut:
    id: str
    label: str
    study_id: str
    dependency: str
    room: str | None = None
    format: str | None = None
    layout_id: str | None = None


def _dependency(study, registry):
    layout = StudyLayout(study.id, study.id, tuple(LayoutPanel(p.id, grouping=p.group_by) for p in study.panels))
    return _definition_reference(layout, registry)["sha256"]


def _validate(shortcut):
    valid_id = isinstance(shortcut.id, str) and re.fullmatch(r"[0-9a-f]{32}", shortcut.id)
    valid_dependency = isinstance(shortcut.dependency, str) and re.fullmatch(r"sha256:[0-9a-f]{64}", shortcut.dependency)
    valid_label = isinstance(shortcut.label, str) and bool(shortcut.label.strip()) and len(shortcut.label) <= 80
    valid_study = isinstance(shortcut.study_id, str) and bool(shortcut.study_id)
    valid_room = shortcut.room is None or isinstance(shortcut.room, str) and bool(shortcut.room)
    valid_layout = shortcut.layout_id is None or (
        isinstance(shortcut.layout_id, str) and bool(re.fullmatch(r"[0-9a-f]{32}", shortcut.layout_id))
    )
    if not all((valid_id, valid_dependency, valid_label, valid_study, valid_room, valid_layout, shortcut.format in (None, "cash", "tournament"))):
        raise ValueError("Invalid local study shortcut")
    return shortcut


def create_shortcut(registry, study_id, label, *, room=None, study_format=None):
    """Capture stable study semantics without opening a database or query."""
    study = registry.get(study_id)
    return _validate(StudyShortcut(uuid4().hex, label, study.id, _dependency(study, registry), room, study_format))


def _layout_dependency(layout, registry):
    data = json.loads(encode_layout(layout, registry))
    del data["name"]  # Renaming a local layout does not change its semantics.
    return content_hash(data)


def create_layout_shortcut(
    layout_store: StudyLayoutStore, layout_id: str, label: str, *,
    room: str | None = None, study_format: str | None = None,
) -> StudyShortcut:
    """Reference a local layout by its persistent ID and current definition."""
    layout = layout_store.load_id(layout_id)
    shortcut = _validate(StudyShortcut(uuid4().hex, label, layout.study_id,
                                        _layout_dependency(layout, layout_store.registry), room, study_format, layout_id))
    layout_context_filters(layout, layout_store.registry, _local_context(shortcut))
    return shortcut


def _local_context(shortcut: StudyShortcut) -> dict[str, Any]:
    context: dict[str, Any] = {} if shortcut.format is None else {"tournament": shortcut.format == "tournament"}
    if shortcut.room is not None:
        context["site"] = shortcut.room
    return context


def layout_shortcut_context(
    shortcut: StudyShortcut, layout: StudyLayout, registry: StudyRegistry, *, available_rooms: Collection[str] = (),
) -> dict[str, Any]:
    """Resolve local room and format constraints without widening a missing room."""
    _validate(shortcut)
    if shortcut.room is not None and shortcut.room not in available_rooms:
        raise ValueError("Requested room is unavailable")
    return layout_context_filters(layout, registry, _local_context(shortcut))


def resolve_layout_shortcut(
    shortcut: StudyShortcut, layout_store: StudyLayoutStore, *, available_rooms: Collection[str] = (),
) -> StudyLayout:
    _validate(shortcut)
    if shortcut.layout_id is None:
        raise ValueError("Shortcut does not refer to a layout")
    layout = layout_store.load_id(shortcut.layout_id)
    if layout.study_id != shortcut.study_id or _layout_dependency(layout, layout_store.registry) != shortcut.dependency:
        raise ValueError("Layout or metric dependency has changed")
    layout_shortcut_context(shortcut, layout, layout_store.registry, available_rooms=available_rooms)
    return layout


def resolve_shortcut(shortcut, explorer, *, available_rooms=()):
    """Resolve explicitly. Missing dependencies or rooms always refuse opening."""
    _validate(shortcut)
    if shortcut.layout_id is not None:
        raise ValueError("Use the layout resolver for a layout shortcut")
    try:
        study = explorer.registry.get(shortcut.study_id)
    except KeyError:
        raise ValueError("Study dependency is missing") from None
    if _dependency(study, explorer.registry) != shortcut.dependency:
        raise ValueError("Study or metric dependency has changed")
    if shortcut.room is not None and shortcut.room not in available_rooms:
        raise ValueError("Requested room is unavailable")
    context = {} if shortcut.format is None else {"tournament": shortcut.format == "tournament"}
    selection = explorer.open_study(shortcut.study_id, context_filters=context, remember=False)
    if not selection.available:
        raise ValueError(selection.unavailable_reason)
    if shortcut.room is not None:
        filters = [study.base_filters, *(study.panel(panel.id).query.resolved()[1] for panel in study.panels)]
        if any("site" in item and item["site"] != shortcut.room for item in filters):
            raise ValueError("Requested room conflicts with the study")
        selection = replace(selection, context_filters={**context, "site": shortcut.room},
                            effective_filters={**selection.effective_filters, "site": shortcut.room})
    return selection


def _shortcut_target(shortcut):
    """Identify a destination independently of its label and local shortcut ID."""
    if shortcut.layout_id is not None:
        return ("layout", shortcut.layout_id)
    return ("study", shortcut.study_id, shortcut.room, shortcut.format)


class StudyShortcutStore:
    """Private local shortcuts, keyed by ID. Loading never resolves or runs a query."""

    def __init__(self, path=None):
        self.path = Path(path) if path is not None else Path(CONFIG_PATH) / "study_shortcuts.json"

    def read(self):
        if not self.path.exists():
            return ()
        if self.path.stat().st_size > 64 * 1024:
            raise ValueError("Local shortcuts file is too large")
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(raw, list):
                raise ValueError("Invalid local shortcuts file")
            entries = tuple(_validate(StudyShortcut(**item)) for item in raw)
            if len({item.id for item in entries}) != len(entries):
                raise ValueError("Duplicate shortcut ID")
            return entries
        except (TypeError, KeyError) as exc:
            raise ValueError("Invalid local shortcuts file") from exc

    def save(self, shortcut, *, replace_existing=False):
        _validate(shortcut)
        entries = {item.id: item for item in self.read()}
        if shortcut.id in entries and not replace_existing:
            raise ValueError("Shortcut ID already exists")
        if replace_existing and shortcut.id not in entries:
            raise ValueError("Shortcut ID does not exist")
        if any(item.id != shortcut.id and _shortcut_target(item) == _shortcut_target(shortcut)
               for item in entries.values()):
            raise ValueError("A shortcut for this target already exists")
        entries[shortcut.id] = shortcut
        data = json.dumps([asdict(entries[key]) for key in sorted(entries)], ensure_ascii=False, indent=2)
        if len(data.encode("utf-8")) > 64 * 1024:
            raise ValueError("Local shortcuts file is too large")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".study-shortcuts-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(data)
            os.replace(tmp, self.path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
