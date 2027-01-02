"""Qt-free navigation model for the spot-first Study Explorer (#360)."""

from __future__ import annotations

import json
import os
import stat
import tempfile
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from .analytics_query import FILTERS
from .Configuration import CONFIG_PATH
from .i18n import N_, gettext
from .research_studies import StudyRegistry, StudySpec

HISTORY_VERSION: Final[int] = 1
MAX_RECENT: Final[int] = 8
GLOBAL_CONTEXT_FILTERS: Final[frozenset[str]] = frozenset(
    {"game", "tournament", "max_seats", "hero", "player", "stake_bb", "date_from", "date_to"},
)

_CATEGORY_LABELS: Final[dict[str, str]] = {
    "preflop": N_("Preflop"),
    "single-raised": N_("Single-Raised Pots"),
    "three-bet-pot": N_("3-bet Pots"),
    "four-bet-pot": N_("4-bet Pots"),
    "population": N_("Database / Population"),
}
_CATEGORY_DESCRIPTIONS: Final[dict[str, str]] = {
    "preflop": N_("Opening, defending, 3-betting and squeezing before the flop."),
    "single-raised": N_("Study the raiser and caller across common SRP streets."),
    "three-bet-pot": N_("Understand aggression and defence after a 3-bet."),
    "four-bet-pot": N_("Keep rare 4-bet-pot decisions compact and interpretable."),
    "population": N_("Compare your decisions with the wider database population."),
}
_CATEGORY_ORDER: Final[tuple[str, ...]] = (
    "preflop",
    "single-raised",
    "three-bet-pot",
    "four-bet-pot",
    "population",
)

_SEGMENT_LABELS: Final[dict[str, str]] = {
    "aggressor": N_("Aggressor"),
    "aggressor-ip": N_("Aggressor in position"),
    "aggressor-oop": N_("Aggressor out of position"),
    "all-in": N_("All-in"),
    "bb-faces-barrel": N_("Big blind faces a barrel"),
    "bb-first-to-act": N_("Big blind first to act"),
    "blind-defence": N_("Blind defence"),
    "blind-vs-blind": N_("Blind versus blind"),
    "btn-after-checkback": N_("Button after checking back"),
    "btn-faces-lead": N_("Button faces a lead"),
    "btn-faces-probe": N_("Button faces a probe"),
    "btn-two-barrels": N_("Button after two barrels"),
    "caller-ip": N_("Caller in position"),
    "caller-oop": N_("Caller out of position"),
    "defender": N_("Defender"),
    "defender-oop": N_("Defender out of position"),
    "facing-3bet": N_("Facing a 3-bet"),
    "facing-open": N_("Facing an open"),
    "flop": N_("Flop"),
    "pfr": N_("Preflop raiser"),
    "pfr-ip": N_("Preflop raiser in position"),
    "pfr-oop": N_("Preflop raiser out of position"),
    "plo_river_srp_bb_facing_pot_after_checks": N_("Big blind faces a pot bet after checks"),
    "plo_river_srp_btn_facing_pot_after_checks": N_("Button faces a pot bet after checks"),
    "postflop": N_("Postflop"),
    "rfi": N_("Raise first in"),
    "river": N_("River"),
    "squeeze": N_("Squeeze"),
    "turn": N_("Turn"),
}


def _search_key(value: str) -> str:
    """Match poker terms with or without punctuation and accents."""
    folded = unicodedata.normalize("NFKD", value.casefold())
    return "".join(char for char in folded if char.isalnum())


def _category_id(study: StudySpec) -> str:
    if study.path and study.path[0] == "postflop" and len(study.path) > 1:
        return study.path[1]
    return study.path[0] if study.path else "population"


def _segment_label(segment: str) -> str:
    if segment in _CATEGORY_LABELS:
        return gettext(_CATEGORY_LABELS[segment])
    return gettext(_SEGMENT_LABELS.get(segment, segment.replace("-", " ").title()))


@dataclass(frozen=True)
class StudyCategory:
    """One landing-page card generated from study paths."""

    id: str
    label: str
    description: str
    study_count: int


@dataclass(frozen=True)
class StudyFormat:
    """Cash or tournament, as the landing page offers it."""

    id: str
    tournament: bool
    label: str
    study_count: int


@dataclass(frozen=True)
class StudyGame:
    """One game the shipped study library covers, for the landing page."""

    id: str
    label: str
    study_count: int


#: The games the shipped packs declare, named the way a player says them
#: rather than the way the database stores them. The key is the stored
#: ``Gametypes.category`` token, so choosing one narrows the query as well as
#: the list; an unlisted token falls back to its own spelling rather than
#: being hidden.
GAME_LABELS: Final[dict[str, str]] = {
    "holdem": N_("Hold'em"),
    "omahahi": N_("Pot-Limit Omaha 4c"),
    "omahahilo": N_("Omaha Hi/Lo"),
    "5_omahahi": N_("Pot-Limit Omaha 5c"),
    "6_omahahi": N_("6-card PLO"),
}

#: A population of several games that players name as one (#822).
COMBINED_GAME_LABELS: Final[dict[frozenset[str], str]] = {
    frozenset({"omahahi", "5_omahahi"}): N_("PLO 4c + 5c"),
}


def game_label(game: str | list[str] | tuple[str, ...]) -> str:
    """The readable name of one stored game category or a combined population."""
    if not isinstance(game, str):
        combined = COMBINED_GAME_LABELS.get(frozenset(game))
        if combined is not None:
            return gettext(combined)
        return " + ".join(game_label(value) for value in game)
    label = GAME_LABELS.get(game)
    return gettext(label) if label is not None else game.replace("_", " ").title()


@dataclass(frozen=True)
class StudyListRow:
    """A catalog row identified by registry ID, independent of its display text."""

    study_id: str
    title: str
    context: str
    accessible_name: str
    favorite: bool


def _list_row(study: StudySpec, favorite: bool, show_pack: bool = False) -> StudyListRow:
    # Remove only a redundant format/game prefix from the display title.
    # The full title and description remain available to assistive technology.
    title = gettext(study.title)
    for prefix in ("MTT · ", "PLO · ", "PLO4 · ", "PLO5 · "):
        if title.startswith(prefix):
            title = title[len(prefix) :]
            break
    games = " + ".join(game_label(game) for game in study.games)
    if len(study.games) > 1:
        games = game_label(study.games)
    parts = [games] if games else []
    if study.tournament is not None:
        parts.append(gettext(N_("Tournaments") if study.tournament else N_("Cash games")))
    if study.table_size:
        parts.append(f"{study.table_size}-max")
    parts.extend(_segment_label(segment) for segment in study.path)
    if show_pack and study.pack:
        parts.append(study.pack)
    context = " · ".join(parts)
    accessible_name = " · ".join(part for part in (gettext(study.title), context, gettext(study.description)) if part)
    return StudyListRow(study.id, title, context, accessible_name, favorite)


@dataclass(frozen=True)
class StudySelection:
    """A study opened with the context the user chose on the landing page."""

    study: StudySpec
    context_filters: Mapping[str, Any] = field(default_factory=dict)
    variable_values: Mapping[str, Any] = field(default_factory=dict)
    effective_filters: Mapping[str, Any] = field(default_factory=dict)
    unavailable_reason: str | None = None

    @property
    def available(self) -> bool:
        return self.unavailable_reason is None


class StudyHistory:
    """Small persistent state: IDs and variable choices, never query results."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else Path(CONFIG_PATH) / "research_study_history.json"
        self.recent: list[dict[str, Any]] = []
        self.favorites: list[str] = []
        self.load()

    def _read(self) -> Mapping[str, Any] | None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        if (not isinstance(raw, Mapping) or not isinstance(raw.get("version"), int)
                or isinstance(raw.get("version"), bool)
                or raw["version"] != HISTORY_VERSION):
            raise ValueError("Unsupported study history")
        recent, favorites = raw.get("recent", []), raw.get("favorites", [])
        if (not isinstance(recent, list) or not isinstance(favorites, list)
                or any(not isinstance(item, Mapping) or not isinstance(item.get("study_id"), str)
                       or not isinstance(item.get("variables", {}), Mapping) for item in recent)
                or any(not isinstance(item, str) for item in favorites)):
            raise ValueError("Invalid study history")
        return raw

    def load(self) -> None:
        try:
            raw = self._read()
        except (OSError, ValueError, UnicodeError):
            return
        if raw is None:
            return
        recent = raw.get("recent", [])
        favorites = raw.get("favorites", [])
        if isinstance(recent, list):
            self.recent = [
                {"study_id": str(item["study_id"]), "variables": dict(item.get("variables", {}))}
                for item in recent
                if isinstance(item, Mapping) and item.get("study_id")
            ][:MAX_RECENT]
        if isinstance(favorites, list):
            self.favorites = [str(study_id) for study_id in favorites if study_id]

    def save(self) -> bool:
        """Preserve unreadable or newer histories and tolerate read-only profiles."""
        payload = {"version": HISTORY_VERSION, "recent": self.recent[:MAX_RECENT], "favorites": self.favorites}
        temporary = None
        try:
            self._read()
            writable = stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH
            for candidate in (self.path, self.path.parent):
                if candidate.exists() and (not candidate.stat().st_mode & writable or not os.access(candidate, os.W_OK)):
                    return False
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent,
                                             prefix=self.path.name + ".", delete=False) as output:
                temporary = Path(output.name)
                json.dump(payload, output, indent=2)
                output.flush()
                os.fsync(output.fileno())
            temporary.replace(self.path)
        except (OSError, ValueError, UnicodeError):
            return False
        finally:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass
        return True

    def remember(self, study_id: str, variables: Mapping[str, Any]) -> None:
        entry = {"study_id": study_id, "variables": dict(variables)}
        self.recent = [item for item in self.recent if item.get("study_id") != study_id]
        self.recent.insert(0, entry)
        self.recent = self.recent[:MAX_RECENT]
        self.save()

    def toggle_favorite(self, study_id: str) -> bool:
        if study_id in self.favorites:
            self.favorites.remove(study_id)
            favorite = False
        else:
            self.favorites.append(study_id)
            favorite = True
        self.save()
        return favorite


class StudyExplorerModel:
    """Navigation, search and context logic independent of Qt."""

    def __init__(self, registry: StudyRegistry | None = None, state_path: str | Path | None = None) -> None:
        if registry is None:
            from .mixed_game_studies import study_explorer_registry  # noqa: PLC0415

            registry = study_explorer_registry()
        self.registry = registry
        self.history = StudyHistory(state_path)

    def games(self) -> tuple[StudyGame, ...]:
        """The games the shipped studies declare, with how many each has.

        A study declares the games it supports, so the landing page can offer
        the ones this library actually has rather than a hard-coded pair of
        names. Compatible variants share a study. Studies that declare no games apply to any of them and are
        counted in every entry (#368).
        """
        declared: dict[str, int] = {}
        for study in self.registry.studies:
            for game in set(study.games):
                declared[game] = declared.get(game, 0) + 1
        shared = sum(1 for study in self.registry.studies if not study.games)
        return tuple(
            StudyGame(id=game, label=game_label(game), study_count=count + shared)
            for game, count in sorted(declared.items(), key=lambda item: (-item[1], item[0]))
        )

    def formats(self) -> tuple[StudyFormat, ...]:
        """Cash and tournament, with how many studies each one has.

        The landing page needs this for the same reason it needs the games: a
        tournament player opening a library of cash studies has no entry point
        to their own game, and a tournament hand is not a cash hand with one
        extra filter (#369).
        """
        counts = {True: 0, False: 0}
        shared = 0
        for study in self.registry.studies:
            if study.tournament is None:
                shared += 1
            else:
                counts[study.tournament] += 1
        return (
            StudyFormat(id="cash", tournament=False, label="Cash games", study_count=counts[False] + shared),
            StudyFormat(id="tournament", tournament=True, label="Tournaments", study_count=counts[True] + shared),
        )

    def studies_for_scope(
        self,
        game: str | None = None,
        tournament: bool | None = None,
    ) -> tuple[StudySpec, ...]:
        """Every study that applies to one game and format.

        A study declaring neither applies to both, so it is never filtered
        out; one declaring either is offered only for what it declares.
        """
        studies = self.registry.studies
        if game not in (None, "", "any"):
            studies = tuple(study for study in studies if not study.games or game in study.games)
        if tournament is not None:
            studies = tuple(
                study for study in studies if study.tournament is None or study.tournament == bool(tournament)
            )
        return studies

    def studies_for_game(self, game: str | None) -> tuple[StudySpec, ...]:
        """Every study that applies to one game, or all of them for ``None``."""
        return self.studies_for_scope(game)

    def categories(
        self,
        game: str | None = None,
        tournament: bool | None = None,
    ) -> tuple[StudyCategory, ...]:
        studies = self.studies_for_scope(game, tournament)
        counts: dict[str, int] = {}
        for study in studies:
            counts[_category_id(study)] = counts.get(_category_id(study), 0) + 1
        return tuple(
            StudyCategory(
                id=category_id,
                label=gettext(_CATEGORY_LABELS.get(category_id, _segment_label(category_id))),
                description=gettext(_CATEGORY_DESCRIPTIONS.get(category_id, _segment_label(category_id))),
                study_count=counts.get(category_id, 0),
            )
            for category_id in (*_CATEGORY_ORDER, *sorted(set(counts) - set(_CATEGORY_ORDER)))
        )

    def studies_for_category(
        self,
        category_id: str,
        game: str | None = None,
        tournament: bool | None = None,
    ) -> tuple[StudySpec, ...]:
        return tuple(study for study in self.studies_for_scope(game, tournament) if _category_id(study) == category_id)

    def search(
        self,
        text: str = "",
        category_id: str | None = None,
        game: str | None = None,
        tournament: bool | None = None,
    ) -> tuple[StudySpec, ...]:
        wanted = [_search_key(token) for token in text.split() if token.strip()]
        studies = self.studies_for_scope(game, tournament)
        if category_id is not None:
            studies = self.studies_for_category(category_id, game, tournament)
        matches = []
        for study in studies:
            haystack = " ".join(
                (
                    study.title,
                    study.description,
                    gettext(study.title),
                    gettext(study.description),
                    *study.search_terms,
                    *(_segment_label(segment) for segment in study.path),
                    *(panel.title for panel in study.panels),
                    *(gettext(panel.title) for panel in study.panels),
                    *(tag for panel in study.panels for tag in panel.tags),
                ),
            )
            normalized = _search_key(haystack)
            if all(token in normalized for token in wanted):
                matches.append(study)
        return tuple(matches)

    def browse_rows(
        self,
        text: str = "",
        category_id: str | None = None,
        game: str | None = None,
        tournament: bool | None = None,
        collection: str = "all",
        question_id: str | None = None,
    ) -> tuple[StudyListRow, ...]:
        """Return searchable rows in registry order, or most-recent-first order.

        History is intersected with the current catalog and scope. No analytics
        query or history write occurs while browsing or filtering.
        """
        if collection not in ("all", "favorites", "recent"):
            raise ValueError(f"Unknown study collection {collection!r}")
        studies = self.search(text, category_id, game, tournament)
        if question_id is not None:
            matching = {study.id for study in self.registry.question_studies(
                question_id, game=None if game in ("", "any") else game, tournament=tournament,
            )}
            studies = tuple(study for study in studies if study.id in matching)
        if collection == "favorites":
            favorites = set(self.history.favorites)
            studies = tuple(study for study in studies if study.id in favorites)
        elif collection == "recent":
            by_id = {study.id: study for study in studies}
            recent_ids = dict.fromkeys(item["study_id"] for item in self.history.recent)
            studies = tuple(by_id[study_id] for study_id in recent_ids if study_id in by_id)
        title_counts: dict[str, int] = {}
        for study in self.registry.studies:
            title_counts[study.title.casefold()] = title_counts.get(study.title.casefold(), 0) + 1
        return tuple(
            _list_row(study, self.is_favorite(study.id), title_counts[study.title.casefold()] > 1) for study in studies
        )

    def breadcrumbs(self, study: StudySpec) -> tuple[str, ...]:
        return tuple(_segment_label(segment) for segment in study.path) + (gettext(study.title),)

    def open_study(  # noqa: C901, PLR0912 - existing cohesive routine
        self,
        study_id: str,
        *,
        context_filters: Mapping[str, Any] | None = None,
        variable_values: Mapping[str, Any] | None = None,
        remember: bool = True,
    ) -> StudySelection:
        study = self.registry.get(study_id)
        context = dict(context_filters or {})
        variables = dict(variable_values or {})
        unknown_context = sorted(set(context) - GLOBAL_CONTEXT_FILTERS)
        if unknown_context:
            raise ValueError(f"Unknown Study Explorer context filters: {unknown_context}")
        unknown_variables = sorted(set(variables) - set(study.variables))
        if unknown_variables:
            raise ValueError(f"Values are not declared by {study_id}: {unknown_variables}")

        effective = dict(study.base_filters)
        unavailable: str | None = None
        for name, value in {**context, **variables}.items():
            if value in (None, "", "any"):
                continue
            if name in effective and effective[name] != value:
                if name == "game" and study.accepts_game_filter(value):
                    effective[name] = value
                    continue
                unavailable = (
                    f"{study.title} is not available for {name}={value!r}; "
                    f"this study requires {name}={effective[name]!r}"
                )
                continue
            if name not in FILTERS:
                raise ValueError(f"Unknown Study Explorer filter {name!r}")
            effective[name] = value
        if unavailable is None:
            for panel in study.panels:
                for name, value in panel.filters.items():
                    if name in effective and effective[name] != value:
                        unavailable = (
                            f"{study.title} is not available for {name}={effective[name]!r}; "
                            f"panel {panel.title} requires {name}={value!r}"
                        )
                        break
                if unavailable:
                    break
        selection = StudySelection(
            study=study,
            context_filters=context,
            variable_values=variables,
            effective_filters=effective,
            unavailable_reason=unavailable,
        )
        if selection.available and remember:
            self.history.remember(study.id, variables)
        return selection

    def recent_studies(self) -> tuple[StudySpec, ...]:
        by_id = {study.id: study for study in self.registry.studies}
        return tuple(by_id[item["study_id"]] for item in self.history.recent if item["study_id"] in by_id)

    def is_favorite(self, study_id: str) -> bool:
        return study_id in self.history.favorites

    def toggle_favorite(self, study_id: str) -> bool:
        return self.history.toggle_favorite(study_id)


__all__ = [
    "COMBINED_GAME_LABELS",
    "GAME_LABELS",
    "GLOBAL_CONTEXT_FILTERS",
    "HISTORY_VERSION",
    "MAX_RECENT",
    "StudyCategory",
    "StudyExplorerModel",
    "StudyFormat",
    "StudyGame",
    "StudyHistory",
    "StudyListRow",
    "StudySelection",
    "game_label",
]
