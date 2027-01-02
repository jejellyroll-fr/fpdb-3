"""Portable, declarative layouts over registered Study Explorer panels.

Layouts reference the installed catalogue. They never contain query results or
personal population filters. Import is validated before any local file changes.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, uuid4, uuid5

from .Configuration import CONFIG_PATH
from .hand_state_composition import DIMENSIONS as COMPOSITION_DIMENSIONS
from .research_export_manifest import content_hash
from .research_studies import StudyRegistry
from .research_study_dashboard import COMPARISON_MODES, CrossFilter, StudyDashboardModel
from .research_study_explorer import StudySelection
from .sizing_buckets import DEFAULT_BUCKETS, UNKNOWN_BUCKET
from .study_store_lock import study_store_lock

LAYOUT_VERSION = 3
LAYOUT_SUFFIX = ".fpdbstudy"
MAX_LAYOUT_BYTES = 64 * 1024
CHART_TYPES = ("native", "table")
_PRIVATE_DEFINITION_FILTERS = frozenset({
    "hero", "player", "players", "player_id", "identity", "favorite", "review_status",
    "hand_tag_any", "hand_tag_all", "hand_id", "hand_ids",
    "hand_id_from", "hand_id_to", "hand_before", "tournament_id", "session",
    "date_from", "date_to", "site", "site_id",
})
# Only closed vocabularies may cross the sharing boundary. In particular,
# player names, dates, hand IDs, review tags and local cohorts are never saved.
SHARED_FILTERS = {
    "street": frozenset({"preflop", "flop", "turn", "river"}),
    "sizing_bucket": frozenset((*DEFAULT_BUCKETS.labels, UNKNOWN_BUCKET)),
    "facing_sizing_bucket": frozenset((*DEFAULT_BUCKETS.labels, UNKNOWN_BUCKET)),
}


@dataclass(frozen=True)
class LayoutPanel:
    id: str
    chart: str = "native"
    grouping: tuple[str, ...] = ()
    dimension: str | None = None


@dataclass(frozen=True)
class StudyLayout:
    name: str
    study_id: str
    panels: tuple[LayoutPanel, ...]
    comparison: str = "hero"
    min_sample: int | None = None
    filters: tuple[CrossFilter, ...] = ()


def _integer(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 1_000_000_000


def _validate_panels(layout: StudyLayout, study: Any) -> None:
    if not layout.panels or len({p.id for p in layout.panels}) != len(layout.panels):
        raise ValueError("Choose at least one panel with unique IDs")
    originals = {p.id: p for p in study.panels}
    for panel in layout.panels:
        if panel.id not in originals:
            raise ValueError(f"Missing panel or metric: {panel.id}")
        if panel.chart not in CHART_TYPES:
            raise ValueError(f"Unsupported chart type: {panel.chart}")
        original = originals[panel.id]
        if panel.grouping != original.group_by:
            # Grouping changes are supported for matrix panels only.
            if original.kind not in {"position_matrix", "board_matrix"} or len(panel.grouping) not in (1, 2):
                raise ValueError(f"Unsupported grouping for {panel.id}")
        if panel.dimension is not None and (
            original.kind != "hand_strength" or panel.dimension not in COMPOSITION_DIMENSIONS
        ):
            raise ValueError(f"Unsupported dimension for {panel.id}")


def _validate_filters(layout: StudyLayout, study: Any) -> None:
    if len({f.name for f in layout.filters}) != len(layout.filters):
        raise ValueError("Duplicate linked filter")
    for item in layout.filters:
        if item.name not in SHARED_FILTERS or not isinstance(item.value, str) or item.value not in SHARED_FILTERS[item.name]:
            raise ValueError(f"Filter cannot be shared: {item.name}")
        if item.name in study.base_filters and study.base_filters[item.name] != item.value:
            raise ValueError(f"Filter conflicts with study: {item.name}")


def validate_layout(layout: StudyLayout, registry: StudyRegistry) -> StudyLayout:
    """Resolve all references and validate against the installed study engine."""
    if (not isinstance(layout.name, str) or not layout.name.strip() or len(layout.name) > 80
            or any(c in layout.name for c in "/\\") or any(ord(c) < 32 for c in layout.name)):
        raise ValueError("Layout name must contain 1–80 characters without path separators")
    if not isinstance(layout.study_id, str):
        raise ValueError("Invalid study ID")
    try:
        study = registry.get(layout.study_id)
    except KeyError:
        raise ValueError(f"Missing study: {layout.study_id}") from None
    if layout.comparison not in COMPARISON_MODES:
        raise ValueError("Invalid Hero/Field comparison")
    if layout.min_sample is not None and not _integer(layout.min_sample):
        raise ValueError("Invalid minimum sample")
    _validate_panels(layout, study)
    _validate_filters(layout, study)
    # Validate new groupings and metric compatibility through the existing engine.
    originals = {p.id: p for p in study.panels}
    panels = tuple(replace(originals[p.id], group_by=p.grouping) for p in layout.panels)
    resolved = replace(study, panels=panels, default_panel=panels[0].id).validate()
    for panel in panels:
        filters = resolved.panel(panel.id).query.filters
        for item in layout.filters:
            if item.name in filters and filters[item.name] != item.value:
                raise ValueError(f"Filter conflicts with panel {panel.id}: {item.name}")
    return layout


def layout_from_model(model: StudyDashboardModel, name: str, charts: dict[str, str] | None = None) -> StudyLayout:
    """Capture only portable state. Refuse private filters instead of dropping them."""
    state = model.state
    # Context chosen on the landing page can contain private information.
    extra = {k: v for k, v in state.base_filters.items()
             if k not in model.selection.study.base_filters or model.selection.study.base_filters[k] != v}
    if extra or state.variable_values:
        raise ValueError("Clear personal study context and variables before sharing a layout")
    panels = tuple(
        LayoutPanel(p.id, (charts or {}).get(p.id, "native"), p.group_by, state.dimension_overrides.get(p.id))
        for p in model.study.panels
    )
    return StudyLayout(name.strip(), state.study_id, panels, state.comparison, model.minimum_override,
                       state.cross_filters)


def layout_context(layout: StudyLayout, registry: StudyRegistry, context: dict | None = None) -> dict:
    """Validate local population context against every selected panel."""
    context = dict(context or {})
    if any(key not in {"site", "tournament"} for key in context):
        raise ValueError("Unsupported local layout context")
    if ("site" in context and (not isinstance(context["site"], str) or not context["site"])
            or "tournament" in context and not isinstance(context["tournament"], bool)):
        raise ValueError("Invalid local layout context")
    study = registry.get(layout.study_id)
    for panel in layout.panels:
        filters = study.panel(panel.id).query.resolved()[1]
        for key, value in context.items():
            if key in filters and filters[key] != value:
                raise ValueError(f"Local context conflicts with panel {panel.id}: {key}")
    return context


def open_layout(layout: StudyLayout, registry: StudyRegistry, *, context_filters: dict | None = None) -> StudyDashboardModel:
    """Create independent state, leaving the built-in study unchanged."""
    validate_layout(layout, registry)
    context = layout_context(layout, registry, context_filters)
    study = registry.get(layout.study_id)
    originals = {p.id: p for p in study.panels}
    panels = tuple(replace(originals[p.id], group_by=p.grouping) for p in layout.panels)
    study = replace(study, panels=panels, default_panel=panels[0].id)
    selection = StudySelection(study, context_filters=context, effective_filters={**study.base_filters, **context})
    model = StudyDashboardModel(selection, min_sample=layout.min_sample)
    model.set_comparison(layout.comparison)
    for panel in layout.panels:
        if panel.dimension is not None:
            model.set_panel_dimension(panel.id, panel.dimension)
    for item in layout.filters:
        model.add_cross_filter(item.name, item.value)
    return model


def encode_layout(layout: StudyLayout, registry: StudyRegistry) -> str:
    validate_layout(layout, registry)
    return json.dumps({
        "version": LAYOUT_VERSION, "name": layout.name, "study_id": layout.study_id,
        "dependency": _definition_reference(layout, registry),
        "panels": [{"id": p.id, "chart": p.chart, "grouping": list(p.grouping), "dimension": p.dimension}
                   for p in layout.panels],
        "comparison": layout.comparison, "min_sample": layout.min_sample,
        "filters": {f.name: f.value for f in layout.filters},
    }, ensure_ascii=False, indent=2) + "\n"


def _definition_reference(layout: StudyLayout, registry: StudyRegistry, *, version: int = LAYOUT_VERSION) -> dict[str, Any]:
    """Fingerprint installed semantics without exporting the study or metric code.

    Labels are deliberately excluded so the same layout works in every locale.
    The receiving profile must have the referenced study pack installed.
    """
    study = registry.get(layout.study_id)
    if study.pack and not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", study.pack):
        raise ValueError("Invalid study pack identity")
    panels = []
    for selected in layout.panels:
        panel = study.panel(selected.id)
        metric, filters, numerator = panel.query.resolved()
        if _PRIVATE_DEFINITION_FILTERS.intersection(filters) or _PRIVATE_DEFINITION_FILTERS.intersection(numerator):
            raise ValueError("Private study dependencies cannot be shared")
        panels.append({"id": selected.id, "kind": panel.kind, "metric": asdict(metric),
                       "filters": filters, "numerator": numerator, "group_by": selected.grouping,
                       "dimension": selected.dimension or panel.dimension, "requires": panel.requires,
                       "adapter": panel.adapter,
                       "min_sample": layout.min_sample if layout.min_sample is not None else panel.min_sample})
    definition = {"study_id": study.id, "panels": panels}
    if version >= 3:
        # Availability can change without changing the compiled SQL query.
        definition["games"] = study.games
        for selected, panel_data in zip(layout.panels, panels, strict=True):
            spec = next(p for p in study.panels if p.id == selected.id)
            panel_data["holdem_only"] = spec.holdem_only
            panel_data["available"] = study.panel(selected.id).available
    return {"pack": study.pack or None, "sha256": content_hash(definition)}


def _check_layout_fields(raw: Any) -> None:
    fields = {"version", "name", "study_id", "panels", "comparison", "min_sample", "filters"}
    if not isinstance(raw, dict) or not _integer(raw.get("version")) or raw["version"] not in (1, 2, LAYOUT_VERSION):
        raise ValueError("Unsupported layout version or fields")
    if raw["version"] >= 2:
        fields.add("dependency")
    if set(raw) != fields:
        raise ValueError("Unsupported layout version or fields")


def decode_layout(data: str, registry: StudyRegistry) -> StudyLayout:
    if len(data.encode("utf-8")) > MAX_LAYOUT_BYTES:
        raise ValueError("Layout file is too large")
    try:
        raw = json.loads(data)
        _check_layout_fields(raw)
        if not isinstance(raw["panels"], list) or not isinstance(raw["filters"], dict):
            raise ValueError("Invalid layout panels or filters")
        panels = []
        for p in raw["panels"]:
            if not isinstance(p, dict) or set(p) != {"id", "chart", "grouping", "dimension"}:
                raise ValueError("Invalid panel definition")
            valid_names = isinstance(p["id"], str) and isinstance(p["chart"], str)
            valid_grouping = isinstance(p["grouping"], list) and all(isinstance(g, str) for g in p["grouping"])
            valid_dimension = p["dimension"] is None or isinstance(p["dimension"], str)
            if not (valid_names and valid_grouping and valid_dimension):
                raise ValueError("Invalid panel definition")
            panels.append(LayoutPanel(p["id"], p["chart"], tuple(p["grouping"]), p["dimension"]))
        layout = StudyLayout(raw["name"], raw["study_id"], tuple(panels), raw["comparison"], raw["min_sample"],
                             tuple(CrossFilter(k, v, k) for k, v in raw["filters"].items()))
        validate_layout(layout, registry)
        if raw["version"] >= 2 and raw["dependency"] != _definition_reference(layout, registry, version=raw["version"]):
            raise ValueError("Study or metric dependency has changed. Install the matching study pack before opening.")
        return layout
    except (TypeError, KeyError) as exc:
        raise ValueError("Invalid layout definition") from exc


class StudyLayoutStore:
    """Local named layouts, atomically replaced only after successful validation."""

    def __init__(self, registry: StudyRegistry, path: Path | None = None) -> None:
        self.registry = registry
        self.path = path or Path(CONFIG_PATH) / "study_layouts.json"

    def _entries(self) -> dict[str, dict[str, str]]:
        if not self.path.exists():
            return {}
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("Invalid local layout store")
        if raw.get("version") == 2 and isinstance(raw.get("entries"), dict):
            entries = raw["entries"]
            if (set(raw) != {"version", "entries"} or any(
                not re.fullmatch(r"[0-9a-f]{32}", key) or not isinstance(value, dict)
                or set(value) != {"name", "data"} or not all(isinstance(v, str) for v in value.values())
                for key, value in entries.items()
            ) or len({v["name"] for v in entries.values()}) != len(entries)):
                raise ValueError("Invalid local layout store")
            return entries
        if any(not isinstance(v, str) for v in raw.values()):
            raise ValueError("Invalid local layout store")
        # Legacy names acquire deterministic IDs on the first subsequent save.
        return {uuid5(NAMESPACE_URL, "fpdb:study-layout:" + name).hex: {"name": name, "data": data}
                for name, data in raw.items()}

    def read(self) -> dict[str, str]:
        """Keep the name-indexed view used by the layout library."""
        return {entry["name"]: entry["data"] for entry in self._entries().values()}

    def id_for_name(self, name: str) -> str:
        for key, entry in self._entries().items():
            if entry["name"] == name.casefold():
                return key
        raise ValueError("Layout does not exist")

    def load_id(self, layout_id: str) -> StudyLayout:
        entry = self._entries().get(layout_id)
        if entry is None:
            raise ValueError("Layout does not exist")
        return decode_layout(entry["data"], self.registry)

    def save(self, layout: StudyLayout, *, overwrite: bool = False, layout_id: str | None = None) -> None:
        with study_store_lock(self.path):
            self._save_locked(layout, overwrite=overwrite, layout_id=layout_id)

    def _save_locked(self, layout: StudyLayout, *, overwrite: bool, layout_id: str | None) -> None:
        data = encode_layout(layout, self.registry)
        entries = self._entries()
        name = layout.name.casefold()
        existing = next((key for key, value in entries.items() if value["name"] == name), None)
        if layout_id is not None and (not overwrite or layout_id not in entries):
            raise ValueError("Layout ID does not exist or cannot be replaced")
        if existing is not None and (not overwrite or layout_id is not None and layout_id != existing):
            raise ValueError("A layout with this name already exists")
        key = layout_id or existing or uuid4().hex
        entries[key] = {"name": name, "data": data}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".study-layouts-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump({"version": 2, "entries": entries}, stream, ensure_ascii=False, indent=2)
            os.replace(tmp, self.path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
