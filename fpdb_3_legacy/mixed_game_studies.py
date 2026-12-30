"""Study Explorer adapter for the same variant-scoped HUD analytics catalogue."""

from __future__ import annotations

from functools import lru_cache

from .i18n import gettext
from .mixed_game_catalog import MIXED_GAMES, builtin_mixed_game_definitions
from .research_studies import StudyPanelSpec, StudyRegistry, StudySpec, builtin_studies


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
                                   numerator=definition.numerator, min_sample=definition.display.min_sample)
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


def study_explorer_registry(locale: str = "en") -> StudyRegistry:
    """Include available mixed-game studies in the offline explorer."""
    return _study_explorer_registry(locale.split("_")[0])
