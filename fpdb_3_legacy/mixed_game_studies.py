"""Study Explorer adapter for the same variant-scoped HUD analytics catalogue."""

from __future__ import annotations

from dataclasses import replace
from functools import lru_cache
from pathlib import Path

from . import analytics_definitions, stat_packs
from .i18n import gettext
from .mixed_game_catalog import MIXED_GAMES, builtin_mixed_game_definitions
from .research_studies import StudyPanelSpec, StudyRegistry, StudySpec, StudyValidationError, builtin_studies


def mixed_game_studies(locale: str = "en") -> tuple[StudySpec, ...]:
    """Build offline studies from scalar definitions, keeping each variant separate."""
    catalogue = builtin_mixed_game_definitions()
    studies = []
    for game, game_label in MIXED_GAMES:
        for item in catalogue[game]:
            definition = item.definition
            label = definition.display.label_for(locale) or definition.name
            kind = "frequency" if definition.display.fmt == "percentage" else "headline"
            panel = StudyPanelSpec(id="overview", title=label, kind=kind, metric=definition.metric,
                                   numerator=definition.numerator, group_by=definition.group_by,
                                   min_sample=definition.display.min_sample)
            hands = StudyPanelSpec(id="hands", title=gettext("Hands"), kind="hands", metric=definition.metric,
                                   numerator=definition.numerator)
            studies.append(StudySpec(
                id=f"mixed-{game}-{definition.name}", title=f"{gettext(game_label)} · {label}",
                path=("mixed games", game), base_filters=item.filters,
                variables=("player", "site", "date_from", "date_to"), panels=(panel, hands),
                game=game, table_size=None, min_sample=definition.display.min_sample,
                description=definition.display.description_for(locale), default_panel="overview",
                pack="mixed-games", questions=("mixed-game",),
            ))
    return tuple(studies)


@lru_cache(maxsize=8)
def _study_explorer_registry(locale: str) -> StudyRegistry:
    return StudyRegistry((*builtin_studies().studies, *mixed_game_studies(locale)))


def study_explorer_registry(locale: str = "en", *, packs_dir: str | Path | None = None) -> StudyRegistry:
    """Include studies from enabled stat packs, refreshed after each pack change."""
    locale = locale.split("_")[0]
    base = _study_explorer_registry(locale)
    custom = []
    for pack in stat_packs.enabled_packs(packs_dir):
        pack_panels = []
        for definition in pack.definitions:
            fragments = {**analytics_definitions.FILTER_FRAGMENTS, **pack.fragments}
            query = analytics_definitions.resolve_query(definition, fragments=fragments)
            metric, filters, numerator = query.resolved()
            title = definition.display.label_for(locale) or definition.name
            panels = tuple(
                StudyPanelSpec(id=panel_id, title=label, kind=kind, metric=query.metric,
                               numerator=numerator, min_sample=definition.display.min_sample,
                               group_by=query.group_by if panel_id == "overview" else ())
                for panel_id, label, kind in (
                    ("overview", title, "frequency" if metric.frequency else "headline"),
                    ("hands", gettext("Hands"), "hands"),
                )
            )
            try:
                study = StudySpec(id=f"stat-{definition.name}", title=title, path=("custom statistics", pack.id),
                                  base_filters=filters, variables=(), panels=panels, pack=pack.id,
                                  min_sample=definition.display.min_sample, default_panel="overview",
                                  description=definition.display.description_for(locale))
            except StudyValidationError:
                # Some HUD metrics cannot be represented by a Study Explorer panel.
                continue
            custom.append(study)
            pack_panels.append(replace(panels[0], id=definition.name, filters=filters))
        if len(pack_panels) > 1:
            common = {
                name: value for name, value in pack_panels[0].filters.items()
                if all(name in panel.filters and panel.filters[name] == value for panel in pack_panels[1:])
            }
            custom.append(StudySpec(
                id=f"stats-{pack.id}", title=pack.name, path=("custom statistics", pack.id),
                base_filters=common, variables=(), panels=tuple(
                    replace(panel, filters={k: v for k, v in panel.filters.items() if k not in common})
                    for panel in pack_panels
                ), pack=pack.id,
                default_panel=pack_panels[0].id, description=pack.description,
            ))
    return StudyRegistry((*base.studies, *custom)) if custom else base
