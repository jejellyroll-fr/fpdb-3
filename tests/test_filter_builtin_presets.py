"""The report presets fpdb ships with, beside the user's own (#1090). Qt-free."""

from __future__ import annotations

from pathlib import Path
from typing import Final

import pytest

from fpdb_3_legacy import date_presets as dp
from fpdb_3_legacy import filter_builtin_presets as shipped
from fpdb_3_legacy import i18n_compile
from fpdb_3_legacy.filter_builtin_presets import (
    CATALOGUE,
    Offered,
    display_name,
    get,
    is_offered,
    keys_of,
    resolve,
)
from fpdb_3_legacy.filter_model import FilterState, PeriodValue, Scope, Selection, capabilities_from_display
from fpdb_3_legacy.filter_presets import Preset, PresetEdit, PresetRepository, decode_state, preview_preset
from fpdb_3_legacy.tourney_format import FORMAT_KNOCKOUT

LOCALE_DIR = Path(__file__).resolve().parent.parent / "locale"

NLHE = "builtin:cash:nlhe"
PLO = "builtin:cash:plo"
KNOCKOUTS = "builtin:tournament:knockouts_this_month"
LAST_7 = "builtin:time:last7"

CASH = capabilities_from_display("filters", {"Games": True, "Limits": True, "Dates": True, "UseType": "ring"})
CASH_WITHOUT_STAKES = capabilities_from_display("filters", {"Games": True, "Dates": True, "UseType": "ring"})
TOURNAMENT = capabilities_from_display(
    "filters",
    {"Games": True, "TourneyBuyin": True, "TourneyFormat": True, "Dates": True, "UseType": "tour"},
)
#: What a database with a no limit and a pot limit stake offers, plus one it cannot want.
STAKES = ("100nl", "100pl", "50fl")
GAMES = ("holdem", "omahahi", "razz")


def catalogue_entry(key: str):
    """The shipped preset with this key; the test says so if the catalogue names none."""
    preset = get(key)
    assert preset is not None
    return preset


def as_preset(key: str, *, available: dict[str, tuple[str, ...]]) -> Preset:
    """What the selector holds for a shipped preset on a cash report (#1090)."""
    preset = catalogue_entry(key)
    return Preset(preset.key, display_name(preset), Scope.CASH, resolve(preset, available))


def test_every_shipped_preset_is_readable_by_the_saved_format() -> None:
    """A shipped preset is the same vocabulary as a saved one: invalid ones fail here (#1090)."""
    for preset in CATALOGUE:
        _state, problems = decode_state(resolve(preset, {"games": GAMES, "stakes": STAKES}))
        assert not problems, preset.key
        assert preset.name and preset.description
        assert preset.scopes


def test_the_keys_are_stable_and_cannot_be_a_user_preset_id() -> None:
    """A key is what the selector holds: never a translated name, never a uuid4 id."""
    keys = [preset.key for preset in CATALOGUE]
    assert len(set(keys)) == len(keys)
    assert all(key.startswith("builtin:") for key in keys)
    # A user preset's id is twelve hexadecimal characters, so it can never spell a key.
    assert not [key for key in keys if all(character in "0123456789abcdef" for character in key)]


def test_a_shipped_preset_names_no_date_hero_or_database() -> None:
    """Relative periods stay names, and what belongs to the reader is not in the catalogue."""
    for preset in CATALOGUE:
        assert "hero" not in preset.criteria, preset.key
        period = preset.criteria.get("period")
        if isinstance(period, dict):
            assert period["preset"] in dp.PRESETS
            assert period["preset"] != dp.CUSTOM  # a shipped preset cannot hold two dates
            assert (period["start"], period["end"]) == (None, None)


def test_the_values_are_the_ones_the_database_offers_now() -> None:
    """A stake key carries the big blind, so the catalogue names a structure, not a stake."""
    nlhe = resolve(catalogue_entry(NLHE), {"games": GAMES, "stakes": STAKES})
    plo = resolve(catalogue_entry(PLO), {"games": GAMES, "stakes": STAKES})

    assert keys_of(nlhe["stakes"]) == ("100nl",)
    assert keys_of(plo["stakes"]) == ("100pl",)
    assert keys_of(nlhe["games"]) == ("holdem",)
    assert keys_of(plo["games"]) == ("omahahi",)


def test_short_deck_holdem_is_not_regular_holdem() -> None:
    """``6_holdem`` is Six-plus Hold'em, a different game: the preset keeps it apart.

    The rooms spell it ``ShortDeck`` (GGPoker), ``6+ Hold'em`` (PokerStars),
    ``Six Plus Hold'em`` (Winning, iPoker) and ``Short Deck Holdem`` (KingsClub),
    and all of them store the category ``6_holdem``.
    """
    resolved = resolve(catalogue_entry(NLHE), {"games": ("holdem", "6_holdem"), "stakes": STAKES})

    assert keys_of(resolved["games"]) == ("holdem",)
    assert resolve(catalogue_entry(NLHE), {"games": ("6_holdem",), "stakes": STAKES})["games"] == {
        "mode": "none",
        "values": [],
    }


def test_heldem_is_not_read_from_a_subset_the_catalogue_did_not_ask_for() -> None:
    """A value the database has but the preset did not ask for is never selected."""
    resolved = resolve(catalogue_entry(NLHE), {"games": (*GAMES, "studhi"), "stakes": (*STAKES, "5cn")})

    assert keys_of(resolved["games"]) == ("holdem",)
    assert "studhi" not in keys_of(resolved["games"])
    assert "5cn" not in keys_of(resolved["stakes"])  # cap no-limit is not no limit


def test_a_value_that_has_gone_leaves_none_never_all() -> None:
    """An unavailable variant must not become an unrestricted selection (#1090)."""
    resolved = resolve(catalogue_entry(NLHE), {"games": ("razz",), "stakes": ("50fl",)})

    assert resolved["games"] == {"mode": "none", "values": []}
    assert resolved["stakes"] == {"mode": "none", "values": []}
    state, problems = decode_state(resolved)
    assert not problems
    assert state.get("stakes") is not None
    assert state.get("stakes").mode.value == "none"  # never "all"


def test_a_preset_this_database_cannot_satisfy_is_not_offered() -> None:
    """No no-limit stake, or no Hold'em hand, means the entry is left out of the list."""
    assert is_offered(catalogue_entry(NLHE), CASH, {"games": GAMES, "stakes": STAKES}, {"games", "stakes"})
    assert not is_offered(catalogue_entry(NLHE), CASH, {"games": GAMES, "stakes": ("50fl",)}, {"games", "stakes"})
    assert not is_offered(catalogue_entry(NLHE), CASH, {"games": ("razz",), "stakes": STAKES}, {"games", "stakes"})


def test_a_preset_is_not_offered_on_a_report_of_the_other_scope() -> None:
    assert not is_offered(catalogue_entry(NLHE), TOURNAMENT, {"games": GAMES, "stakes": STAKES}, {"games"})
    assert not is_offered(catalogue_entry(KNOCKOUTS), CASH, {}, {"period", "tourney_format"})
    assert is_offered(catalogue_entry(KNOCKOUTS), TOURNAMENT, {}, {"games", "period", "tourney_format"})


def test_a_preset_needs_one_criterion_this_report_shows() -> None:
    """A report with no control the preset names has nothing to gain from it."""
    only_period = capabilities_from_display("filters", {"Dates": True, "UseType": "ring"})

    assert not is_offered(catalogue_entry(NLHE), only_period, {}, {"period"})
    assert is_offered(catalogue_entry(LAST_7), only_period, {}, {"period"})


def test_a_field_the_report_has_no_control_for_is_kept_and_never_disappears() -> None:
    """The Graph Viewer has no stakes control: the preset is offered and says so (#1089)."""
    resolved = resolve(catalogue_entry(NLHE), {"games": GAMES})
    state, problems = decode_state(resolved)
    assert not problems
    assert "stakes" in state.criteria()  # kept, not dropped: the preview names it

    screen = PresetEdit(FilterState.of({"games": Selection.all(), "period": PeriodValue()}), {"games": GAMES})
    preview = preview_preset(as_preset(NLHE, available={"games": GAMES}), screen)

    assert "Stakes" in preview.unsupported
    assert is_offered(catalogue_entry(NLHE), CASH_WITHOUT_STAKES, {"games": GAMES}, {"games", "period"})


def test_a_relative_period_is_stored_as_the_name_of_its_preset() -> None:
    for preset in CATALOGUE:
        period = resolve(preset, {})
        if "period" in period:
            assert period["period"]["preset"] in dp.PRESETS
            assert period["period"]["start"] is None


def test_the_knockout_preset_asks_for_a_format_the_selector_knows() -> None:
    resolved = resolve(catalogue_entry(KNOCKOUTS), {})

    assert resolved["tourney_format"] == FORMAT_KNOCKOUT
    assert resolved["period"]["preset"] == dp.THIS_MONTH


def test_resolving_twice_gives_the_same_criteria() -> None:
    """Nothing here reads a clock, a database or a settings file: a start repeats itself."""
    for preset in CATALOGUE:
        first = resolve(preset, {"games": GAMES, "stakes": STAKES})
        second = resolve(preset, {"games": GAMES, "stakes": STAKES})
        assert first == second


def test_a_shipped_preset_is_not_in_the_saved_document() -> None:
    """The catalogue is not a list of presets to create: the repository never sees one."""
    document: list[str] = []
    repository = PresetRepository(lambda: None, document.append)

    assert repository.list() == []
    assert not document  # reading the catalogue wrote nothing, and created nothing


def test_an_unknown_key_is_not_a_shipped_preset() -> None:
    assert get("0123456789ab") is None
    assert get("") is None


def test_the_names_are_message_ids_translated_where_they_are_shown(tmp_path) -> None:
    """The localisation trap this repository has paid for twice (#1139, #1090).

    ``fpdb.pyw`` imports the reports, which import the filter bar, which imports
    this module: a name translated in the table would be fixed in English at that
    moment and stay English under a French catalogue. This reproduces the import
    order rather than a normal start, because the import is the whole of the bug.

    The catalogue is installed process-wide, so the test puts back whatever the
    process had: a translation left on would turn every later test's labels French.
    """
    import builtins
    import importlib

    from fpdb_3_legacy import L10n, localized_formats

    had_translation = "_" in builtins.__dict__
    previous_translation = builtins.__dict__.get("_")
    previous_locale = localized_formats.get_format_locale()
    builtins.__dict__.pop("_", None)  # imported first, with no catalogue
    catalogue = importlib.reload(shipped)
    config = tmp_path / "HUD_config.xml"
    config.write_text('<config><general ui_language="fr_FR"></general></config>')
    try:
        assert catalogue.display_name(catalogue.get(NLHE)) == "No Limit Hold'em"  # the message id itself

        L10n.set_locale_translation(str(config))  # ... and the catalogue arrives afterwards

        assert catalogue.display_name(catalogue.get(LAST_7)) == "7 derniers jours"
        assert catalogue.display_name(catalogue.get(NLHE)) == "Hold'em No Limit"
        assert catalogue.display_name(catalogue.get(KNOCKOUTS)) == "Knockouts de ce mois-ci"
        assert catalogue.display_description(catalogue.get(NLHE)).startswith("Les mains de Hold'em")
    finally:
        if had_translation:
            builtins.__dict__["_"] = previous_translation
        else:
            builtins.__dict__.pop("_", None)
        localized_formats.set_format_locale(previous_locale)
        importlib.reload(shipped)


def test_every_shipped_preset_says_what_it_is_in_french() -> None:
    """An untranslated description falls back to the English source, silently.

    The catalogue is the template's source, so a name or description left
    ``msgstr ""`` reads as English on a French screen and no gate above notices:
    ``msgfmt -c`` accepts an empty translation, and the localisation test beside
    this one pins two strings, not fifteen. The fallback is right for the other
    twelve languages; for French it is the one place the shipped catalogue and
    the translated one must agree, so it is checked here entry by entry.
    """
    messages = i18n_compile.parse_po(LOCALE_DIR / "fpdb-fr_FR.po")
    missing = [
        message for preset in CATALOGUE for message in (preset.name, preset.description) if not messages.get(message)
    ]
    assert missing == []


#: What the French catalogue must say for each shipped message id, word for word.
#: Presence is not enough: a translation handed to the catalogue as several
#: quoted lines is concatenated *literally*, so a line that ends without its
#: space fuses two words ("Écrans " + "cashuniquement.") and no gate reads the
#: result aloud. msgmerge then re-wraps the entry and hides the join inside a
#: line, which is why this pins the text rather than the file's shape.
FRENCH_PRESET_TEXT: Final[dict[str, str]] = {
    "Today": "Aujourd'hui",
    "Last 7 days": "7 derniers jours",
    "This month": "Ce mois-ci",
    "No Limit Hold'em": "Hold'em No Limit",
    "Pot Limit Omaha": "Omaha Pot Limit",
    "Knockouts this month": "Knockouts de ce mois-ci",
    "The hands and tournaments of the poker day you are in, from your day start hour.": (
        "Les mains et les tournois de la journée de poker où vous êtes, à partir de votre heure de début de journée."
    ),
    "The last seven poker days, including today.": "Les sept dernières journées de poker, aujourd'hui compris.",
    "The poker days since the first of the month. A starting point for a review.": (
        "Les journées de poker depuis le premier du mois. Un point de départ pour une revue."
    ),
    "Hold'em hands at the no limit stakes this database holds. Cash screens only.": (
        "Les mains de Hold'em aux limites no limit que cette base contient. Écrans cash uniquement."
    ),
    "Omaha High hands at the pot limit stakes this database holds. Cash screens only.": (
        "Les mains d'Omaha High aux limites pot limit que cette base contient. Écrans cash uniquement."
    ),
    "Knockout tournaments of the month so far, on the screens that can tell a knockout from a freezeout.": (
        "Les tournois knockout du mois en cours, sur les écrans qui savent distinguer un knockout d'un freezeout."
    ),
}


def test_the_french_wording_of_every_shipped_preset_is_pinned() -> None:
    """The exact French text, so a fused or drifted wording fails here."""
    messages = i18n_compile.parse_po(LOCALE_DIR / "fpdb-fr_FR.po")
    assert {message: messages.get(message) for message in FRENCH_PRESET_TEXT} == FRENCH_PRESET_TEXT
    assert {message for preset in CATALOGUE for message in (preset.name, preset.description)} == set(FRENCH_PRESET_TEXT)


def test_a_scope_is_what_a_preset_is_for() -> None:
    """The cash and tournament lists are disjoint, and the period presets serve both."""
    cash = {preset.key for preset in CATALOGUE if preset.scopes == frozenset({Scope.CASH})}
    tournament = {preset.key for preset in CATALOGUE if preset.scopes == frozenset({Scope.TOURNAMENT})}
    both = {preset.key for preset in CATALOGUE if preset.scopes == frozenset(Scope)}

    assert cash == {NLHE, PLO}
    assert tournament == {KNOCKOUTS}
    assert both == {preset.key for preset in CATALOGUE if key_is_time(preset.key)}
    assert cash | tournament | both == {preset.key for preset in CATALOGUE}


def key_is_time(key: str) -> bool:
    return key.startswith("builtin:time:")


@pytest.mark.parametrize("preset", CATALOGUE, ids=lambda preset: preset.key)
def test_a_shipped_preset_never_asks_for_a_value_it_cannot_name(preset) -> None:
    """An :class:`Offered` criterion names ids or structures, never a wildcard."""
    for criterion, asked in preset.criteria.items():
        if isinstance(asked, Offered):
            assert asked.keys or asked.structures, criterion
            assert not [key for key in asked.keys if not key]
