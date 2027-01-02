"""Validated drafts and preview support for the visual stat editor."""

from __future__ import annotations

import json
import re
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import analytics_definitions as definitions
from . import analytics_query as analytics
from . import stat_packs

PACK_PREFIX = "user.editor."
EDITOR_AUTHOR = "fpdb stat editor"
PREVIEW_LIMIT = 5000


def draft_definition(data: dict[str, Any]) -> definitions.StatDefinition:
    """Validate using the same vocabulary and compiler used by the HUD."""
    definition = definitions.parse_definition(data)
    if definition.fragments:
        raise ValueError("Expand fragments before editing this definition")
    spec, _, _ = definition.to_query().resolved()
    if definition.display.fmt == "percentage" and not spec.frequency:
        raise ValueError("Percentage format requires a frequency metric")
    for backend in ("sqlite", "postgresql", "mysql"):
        definitions.compile_definition(definition, backend=backend, placeholder="?" if backend == "sqlite" else "%s")
    return definition


def editable_data(definition: definitions.StatDefinition, fragments: Any) -> dict[str, Any]:
    """Copy a definition without retaining dependencies on its source pack."""
    data = definition.as_dict()
    data["filters"] = dict(definitions.resolve_query(definition, fragments=fragments).filters)
    data["fragments"] = []
    return data


def editor_pack_id(slug: str) -> str:
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,47}", slug):
        raise ValueError("Use 1–48 lowercase letters, digits, underscores or hyphens for the identifier")
    return PACK_PREFIX + slug


def read_editor_pack(slug: str, root: Path) -> stat_packs.StatPack:
    pack_id = editor_pack_id(slug)
    pack = stat_packs.read_pack(root / pack_id)
    if pack.id != pack_id or pack.author != EDITOR_AUTHOR or len(pack.definitions) != 1 or pack.presets or pack.fragments:
        raise ValueError("This pack is not a stat editor pack")
    if pack.definitions[0].name != pack_id + ".stat":
        raise ValueError("Unexpected stat identifier in editor pack")
    return pack


def save_draft(data: dict[str, Any], slug: str, root: Path, *, replace: bool = False) -> stat_packs.StatPack:
    """Stage and validate a complete pack before atomically installing it."""
    pack_id = editor_pack_id(slug)
    if replace:
        read_editor_pack(slug, root)
    data = {**data, "name": pack_id + ".stat"}
    definition = draft_definition(data)
    if not definition.display.label_for().strip():
        raise ValueError("A label is required")
    manifest = {
        "schema": "fpdb_stat_pack",
        "version": 1,
        "id": pack_id,
        "name": definition.display.label_for(),
        "author": EDITOR_AUTHOR,
        "pack_version": "1.0.0",
        "min_fpdb_version": "3.9",
        "definition_schema_version": 1,
        "definitions": ["stats/stat.json"],
    }
    with tempfile.TemporaryDirectory(prefix="fpdb-stat-editor-") as directory:
        folder = Path(directory)
        (folder / "stats").mkdir()
        (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        (folder / "stats" / "stat.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return stat_packs.install_pack(folder, root, replace=replace)


def _preview_query(definition: definitions.StatDefinition, fragments: Any = None) -> analytics.Query:
    if definition.fragments and fragments is None:
        fragments = definitions.load_default_registry().fragments
    return definitions.resolve_query(definition, fragments=fragments)


def _metric_sample(spec, eligible, actions):
    """Report the metric's grain alongside the decision-level ledger."""
    if not (spec.frequency or spec.name == "action_count"):
        return None
    if spec.distinct_hands:
        return {"unit": "hands", "opportunities": len({row[0] for row in eligible}),
                "numerator": len({row[0] for row in actions})}
    return {"unit": "decisions", "opportunities": len(eligible), "numerator": len(actions)}


def preview(db: Any, definition: definitions.StatDefinition, scope: dict[str, Any] | None,
            cancelled: Callable[[], bool] | None = None, *, fragments: Any = None) -> dict[str, Any]:
    """Compare the selected population with an explicit reference population.

    Counts from the metric remain authoritative. Decision rows are bounded so
    the editor cannot accidentally materialize an entire large database.
    """
    def check_cancelled() -> None:
        if cancelled and cancelled():
            raise InterruptedError("Preview cancelled")

    check_cancelled()
    query = _preview_query(definition, fragments)
    spec, filters, numerator = query.resolved()

    def ids(values: dict[str, Any]) -> set[tuple[int, str, int]]:
        check_cancelled()
        rows = analytics.run_decision_ids(db, analytics.Query(metric="opportunities", filters=values, limit=PREVIEW_LIMIT + 1))
        if len(rows) > PREVIEW_LIMIT:
            raise ValueError("Preview exceeds 5,000 decisions. Narrow the reference filters.")
        return set(rows)

    candidates = ids(filters if scope is None else scope)
    eligible = ids(filters)
    # The aggregate below runs the definition's filters. A reference that
    # omits any of those decisions would make its displayed counts disagree
    # with the decision ledger.
    if not eligible <= candidates:
        raise ValueError("Reference population must contain all decisions in the definition. Widen the reference filters.")
    counts_actions = spec.frequency or spec.name == "action_count"
    actions = (ids({**filters, **numerator}) & eligible if numerator else eligible) if counts_actions else set()
    # Enforce the decision bound before starting the potentially expensive
    # aggregate query, and honor cancellation after the ID reads.
    check_cancelled()
    result = analytics.run_query(db, query)
    return {
        "rows": result.rows,
        "display": [
            (row.group, definition.display.render(definition.display.value_of(row))
             if row.opportunities and definition.display.has_sample(row.opportunities) else "-")
            for row in result.rows
        ],
        "candidates": len(candidates),
        "eligible": len(eligible),
        "numerator": len(actions),
        "excluded": len(candidates - eligible),
        "hands": len({row[0] for row in candidates}),
        "metric_sample": _metric_sample(spec, eligible, actions),
        "decisions": [(row, "numerator" if row in actions else "eligible" if row in eligible else "outside population")
                      for row in sorted(candidates)],
        "frequency": spec.frequency,
        "unavailable_reasons": sorted({row.frequency_reason for row in result.rows if row.frequency_reason}),
        "minimum": definition.display.min_sample,
    }


def legal_preview(db: Any, definition: definitions.StatDefinition, metric: str,
                  cancelled: Callable[[], bool] | None = None, *, fragments: Any = None) -> dict[str, Any]:
    """Compare a draft's population with the source-bound NLHE rules (#1604).

    The rules are a separate comparison. They are never substituted into a
    saved declarative statistic or its HUD query.
    """
    from .research_decision_explanations import ExplanationHandle

    handle = ExplanationHandle(db, _preview_query(definition, fragments).filters, metric,
                               min_sample=definition.display.min_sample,
                               cancelled=cancelled, max_selected=PREVIEW_LIMIT)
    try:
        if handle.candidates > PREVIEW_LIMIT:
            raise ValueError("Preview exceeds 5,000 decisions. Narrow the population filters.")
        decisions = []
        for offset in range(0, handle.candidates, 500):
            for record in handle.page(offset, 500):
                identity = (record["database_hand_id"], record["player"], record["action_no"])
                state = "numerator" if record["numerator"] else record["state"]
                decisions.append((identity, state, record["reason"]))
        return {
            "candidates": handle.candidates,
            "eligible": handle.counts["eligible"],
            "numerator": handle.numerator,
            "excluded": handle.counts["excluded"],
            "unknown": handle.counts["unknown"],
            "unsupported": handle.counts["unsupported"],
            "hands": handle.hands,
            "rate": handle.rate,
            "decisions": decisions,
        }
    finally:
        handle.close()
