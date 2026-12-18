"""The presets fpdb ships with, in the sidebar, beside the user's own (#1090)."""

from __future__ import annotations

import json

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox

from fpdb_3_legacy import date_presets as dp
from fpdb_3_legacy.filter_builtin_presets import CATALOGUE, display_description, display_name
from fpdb_3_legacy.filter_model import PeriodValue, Scope, Selection
from fpdb_3_legacy.filter_preset_bar import BUILT_IN, MINE, PresetBar
from fpdb_3_legacy.filter_presets import PresetRepository
from fpdb_3_legacy.Filters import Filters
from tests.helpers import stake_hands

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]

NLHE = "builtin:cash:nlhe"
PLO = "builtin:cash:plo"
KNOCKOUTS = "builtin:tournament:knockouts_this_month"
LAST_7 = "builtin:time:last7"


class Store:
    """The saved document, and every write it took."""

    def __init__(self, raw: str | None = None) -> None:
        self.raw = raw
        self.writes = 0
        self.fail = False

    def read(self) -> str | None:
        return self.raw

    def write(self, value: str | None) -> None:
        if self.fail:
            raise OSError("the settings file is read-only")
        self.raw = value
        self.writes += 1


@pytest.fixture
def store() -> Store:
    return Store()


def make_bar(qtbot, filters: Filters, store: Store, scope: Scope = Scope.CASH) -> PresetBar:
    """A preset selector whose dialogs answer from the test instead of a window."""
    widget = PresetBar(filters, PresetRepository(store.read, store.write, database="main"), scope)
    qtbot.addWidget(widget)
    widget.messages = []  # type: ignore[attr-defined]
    widget.warn = widget.messages.append  # type: ignore[method-assign]
    widget.answers = []  # type: ignore[attr-defined]
    widget.ask_name = lambda title, default="": widget.answers.pop(0)  # type: ignore[method-assign]
    widget.confirm = lambda title, question: True  # type: ignore[method-assign]
    return widget


@pytest.fixture
def report(qtbot, fresh_db):
    """A cash report's sidebar; the game boxes are a fixed set, so a test knows its ids."""

    def build(*, stakes: bool = False) -> Filters:
        display = {"Heroes": True, "Games": True, "Dates": True, "UseType": "ring"}
        display["Limits"] = stakes
        widget = Filters(fresh_db, display)
        qtbot.addWidget(widget)
        widget.cbGames = {k: QCheckBox(k, widget) for k in ("holdem", "omahahi", "razz")}
        for box in widget.cbGames.values():
            box.setChecked(True)
        if stakes:
            widget.cbLimits = {k: QCheckBox(k, widget) for k in ("100nl", "100pl", "50fl")}
            for box in widget.cbLimits.values():
                box.setChecked(True)
        return widget

    return build


@pytest.fixture
def bars(qtbot, store):
    return lambda filters, **kwargs: make_bar(qtbot, filters, store, **kwargs)


def checked(boxes) -> list[str]:
    return [key for key, box in boxes.items() if box.isChecked()]


def rows(widget: PresetBar, source: str | None = None) -> list[str]:
    """The entries of one list, headings left out."""
    return [
        str(widget.combo.itemData(index))
        for index in range(widget.combo.count())
        if widget.source_of(index) is not None and (source is None or widget.source_of(index) == source)
    ]


def choose(widget: PresetBar, key: str) -> None:
    """Choose an entry the way the selector does, without a popup."""
    widget.combo.setCurrentIndex(widget.combo.findData(key))
    widget.combo.activated.emit(widget.combo.currentIndex())


# The two lists are separate, and a shipped preset is not a saved one (#1090).


def test_the_selector_names_the_two_lists_apart(report, bars) -> None:
    selector = bars(report())

    assert selector.combo.itemText(0) == "No preset"
    assert selector.combo.itemText(1) == "Built-in"  # a heading, not a preset
    assert selector.combo.itemData(1) is None
    assert selector.combo.model().item(1).flags() == Qt.ItemFlag.NoItemFlags
    assert selector.combo.model().item(1).font().bold()  # drawn apart from the values under it
    assert not selector.combo.model().item(2).font().bold()
    assert NLHE in rows(selector, BUILT_IN) and PLO in rows(selector, BUILT_IN)
    assert rows(selector, MINE) == []  # nothing saved yet, and no heading for an empty list
    assert "My presets" not in [selector.combo.itemText(index) for index in range(selector.combo.count())]
    assert selector.actions_by_name["copy"].isEnabled() is False  # no preset is chosen yet


def test_the_user_list_gets_its_own_heading_once_something_is_saved(report, bars) -> None:
    selector = bars(report())
    selector.answers.append("My own")
    selector.save_as()

    headings = [selector.combo.itemText(index) for index in range(selector.combo.count())]
    assert headings.index("Built-in") < headings.index("My presets")
    assert len(rows(selector, MINE)) == 1
    assert selector.combo.itemData(headings.index("My presets")) is None  # a heading carries no id
    assert selector.combo.findData("builtin:cash:nlhe") > 0  # and the shipped entries keep theirs


def test_a_shipped_preset_is_named_and_described_for_the_reader(report, bars) -> None:
    selector = bars(report())
    index = selector.combo.findData(NLHE)

    assert selector.combo.itemText(index) == display_name(CATALOGUE[3])
    assert selector.combo.itemData(index, Qt.ItemDataRole.ToolTipRole) == display_description(CATALOGUE[3])


# Choosing one sets the sidebar, and loads nothing (#1087, #1089, #1090).


def test_choosing_a_shipped_preset_applies_its_values_and_queries_nothing(report, bars) -> None:
    filters = report(stakes=True)
    loads: list[int] = []
    filters.display["Button2"] = True
    filters.Button2 = type("B", (), {"click": lambda self: loads.append(1)})()  # type: ignore[assignment]
    selector = bars(filters)

    choose(selector, NLHE)

    assert checked(filters.cbGames) == ["holdem"]
    assert checked(filters.cbLimits) == ["100nl"]
    assert not loads
    assert selector.notice.text().startswith("Will apply:")
    assert "Games" in selector.notice.text() and "Stakes" in selector.notice.text()


def test_a_field_the_report_cannot_show_is_named_before_it_is_applied(report, bars) -> None:
    """A cash preset still applies on a screen with no stakes control, and says so (#1089)."""
    filters = report()  # no stakes control at all
    selector = bars(filters)

    assert NLHE in rows(selector, BUILT_IN)
    choose(selector, NLHE)

    assert "Not available in this report: Stakes" in selector.notice.text()
    assert checked(filters.cbGames) == ["holdem"]


def test_a_heading_is_not_a_preset_and_choosing_it_changes_nothing(report, bars) -> None:
    filters = report(stakes=True)
    selector = bars(filters)
    choose(selector, PLO)
    before = checked(filters.cbGames)

    heading = [index for index in range(selector.combo.count()) if selector.combo.itemText(index) == "Built-in"][0]
    selector.combo.setCurrentIndex(heading)
    selector._chosen(heading)

    assert checked(filters.cbGames) == before
    assert selector.combo.currentData() == PLO  # the selector goes back to what it showed
    assert selector.selected() is not None


# A shipped preset is read-only: the way to edit one is to save a copy (#1090).


def test_a_shipped_preset_offers_only_the_actions_that_cannot_change_it(report, bars) -> None:
    selector = bars(report())
    choose(selector, NLHE)

    for key in ("update", "rename", "duplicate", "delete"):
        assert selector.actions_by_name[key].isEnabled() is False, key
    for key in ("preview", "detach", "copy", "save"):
        assert selector.actions_by_name[key].isEnabled() is True, key


def test_the_read_only_actions_do_nothing_on_a_shipped_preset(report, bars, store) -> None:
    selector = bars(report(stakes=True))
    choose(selector, NLHE)
    selector.answers.append("Renamed")

    selector.update_selected()
    selector.rename_selected()
    selector.duplicate_selected()
    selector.delete_selected()

    assert store.raw is None and store.writes == 0
    assert selector.answers == ["Renamed"]  # none of them even asked for a name


def test_a_saved_preset_keeps_the_actions_it_always_had(report, bars) -> None:
    selector = bars(report())
    selector.answers.append("Mine")
    selector.save_as()

    for key in ("update", "rename", "duplicate", "delete", "preview", "detach"):
        assert selector.actions_by_name[key].isEnabled() is True, key
    assert selector.actions_by_name["copy"].isEnabled() is False  # a copy is of a shipped preset


def test_save_as_a_custom_copy_writes_one_preset_of_the_users(report, bars, store) -> None:
    filters = report(stakes=True)
    selector = bars(filters)
    choose(selector, NLHE)
    selector.answers.append("My NLHE")
    selector.save_copy()

    document = json.loads(store.raw)
    assert [preset["name"] for preset in document["presets"]] == ["My NLHE"]
    assert document["presets"][0]["criteria"] == {
        "games": {"mode": "subset", "values": ["holdem"]},
        "stakes": {"mode": "subset", "values": ["100nl"]},
    }
    assert selector.combo.currentData() == document["presets"][0]["id"]
    assert rows(selector, MINE) == [document["presets"][0]["id"]]
    assert "copy of a built-in preset" in selector.notice.text()
    # The catalogue is not a store: the copy is the only thing written.
    assert len(document["presets"]) == 1


def test_a_copy_never_replaces_a_preset_of_the_same_name(report, bars, store) -> None:
    selector = bars(report(stakes=True))
    selector.answers.append("No Limit Hold'em")
    selector.save_as()  # the user's own preset, called what the shipped one is called
    written, writes = store.raw, store.writes

    choose(selector, NLHE)
    selector.answers.append("No Limit Hold'em")
    selector.save_copy()

    assert store.raw == written and store.writes == writes  # untouched, not replaced
    assert selector.messages and "already exists" in selector.messages[-1]


def test_a_copy_that_is_cancelled_writes_nothing(report, bars, store) -> None:
    selector = bars(report(stakes=True))
    choose(selector, NLHE)
    selector.answers.append(None)  # the name dialog was cancelled

    selector.save_copy()

    assert store.raw is None and store.writes == 0


def test_a_copy_holds_only_the_criteria_the_screen_shows(report, bars, store) -> None:
    """The #1085 rule, for a copy: a screen with no stakes control writes no stake (#1090)."""
    selector = bars(report())  # games, dates, no limits
    choose(selector, NLHE)
    selector.answers.append("From the graph viewer")
    selector.save_copy()

    criteria = json.loads(store.raw)["presets"][0]["criteria"]
    assert criteria == {"games": {"mode": "subset", "values": ["holdem"]}}


# Nothing is created at startup, and a clean or upgraded configuration is left as it is.


def test_a_clean_configuration_gets_the_shipped_list_and_no_document(report, bars, store) -> None:
    selector = bars(report())

    assert rows(selector, BUILT_IN)
    assert store.raw is None and store.writes == 0


def test_an_upgraded_configuration_keeps_its_presets_beside_the_shipped_ones(report, qtbot) -> None:
    """A settings file from an older fpdb: its presets are listed, and not rewritten."""
    saved = {
        "version": 1,
        "presets": [
            {
                "id": "0123456789ab",
                "name": "Old grind",
                "scope": "cash",
                "database": "main",
                "criteria": {"period": {"preset": "last7", "start": None, "end": None}},
            },
        ],
    }
    store = Store(json.dumps(saved))
    selector = make_bar(qtbot, report(), store)

    assert rows(selector, MINE) == ["0123456789ab"]
    assert NLHE in rows(selector, BUILT_IN)
    assert json.loads(store.raw) == saved and store.writes == 0


def test_repeat_startup_adds_no_copy_and_writes_nothing(report, qtbot, store) -> None:
    """The trap the catalogue deliberately avoids: a shipped preset is not created (#1090)."""
    listings = []
    for _ in range(3):
        selector = make_bar(qtbot, report(stakes=True), store)
        listings.append([selector.combo.itemText(index) for index in range(selector.combo.count())])
        selector.deleteLater()

    assert listings[0] == listings[1] == listings[2]
    assert store.raw is None and store.writes == 0


def test_deleting_a_copy_does_not_bring_it_back(report, bars, store) -> None:
    selector = bars(report(stakes=True))
    choose(selector, NLHE)
    selector.answers.append("My NLHE")
    selector.save_copy()
    selector.delete_selected()

    assert rows(selector, MINE) == []
    assert json.loads(store.raw)["presets"] == []  # gone, and no copy recreated
    assert NLHE in rows(selector, BUILT_IN)  # the shipped one is still offered


# What is applied, exactly: the ids a shipped preset selects, and its period read now.


@pytest.fixture
def database_report(qtbot, fresh_db):
    """A report's sidebar with the controls the database itself fills in."""

    def build(*, stakes: bool = True) -> Filters:
        display = {"Heroes": True, "Games": True, "Dates": True, "UseType": "ring"}
        display["Limits"] = stakes
        widget = Filters(fresh_db, display)
        qtbot.addWidget(widget)
        return widget

    return build


def hand_ids(fresh_db, *, limit_type: str, big_blind: int) -> set[int]:
    """The hands at one stake: the reference the applied filters must select."""
    cursor = fresh_db.get_cursor()
    cursor.execute(
        "SELECT h.id FROM Hands h JOIN Gametypes g ON g.id = h.gametypeId WHERE g.limitType = ? AND g.bigBlind = ?",
        (limit_type, big_blind),
    )
    return {row[0] for row in cursor.fetchall()}


def hand_id_of(fresh_db, site_hand_no: int) -> int:
    """The fpdb id of the imported hand the client numbered ``site_hand_no``."""
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands WHERE siteHandNo = ?", (site_hand_no,))
    return int(cursor.fetchone()[0])


def test_the_exact_ids_a_shipped_preset_selects_after_apply(importer, fresh_db, tmp_path, qtbot) -> None:
    """'No Limit Hold'em' is games=holdem and the no limit stakes this database holds.

    Two no limit Hold'em hands, one pot limit and one Omaha Hi/Lo are imported: the
    preset must select the Hold'em hands at the no limit stakes and nothing else.
    """
    stake_hands.import_hands(
        importer,
        tmp_path,
        stake_hands.cash_hand(1, "nl", "0.50", "1.00"),
        stake_hands.cash_hand(2, "pl", "0.50", "1.00"),
        stake_hands.cash_hand(3, "nl", "0.25", "0.50"),
        stake_hands.omaha_hand(),
    )
    filters = Filters(fresh_db, {"Games": True, "Limits": True, "Dates": True, "UseType": "ring"})
    qtbot.addWidget(filters)
    selector = make_bar(qtbot, filters, Store())

    assert PLO not in rows(selector, BUILT_IN)  # this database holds no Omaha High hand
    assert NLHE in rows(selector, BUILT_IN)

    choose(selector, NLHE)

    state = filters.capture_state()
    assert checked(filters.cbGames) == ["holdem"]
    assert checked(filters.cbLimits) == ["100nl", "50nl"]
    assert state.get("games") == Selection.subset(["holdem"])  # one of the two game categories here
    assert state.get("stakes") == Selection.subset(["100nl", "50nl"])  # the no limit stakes, by canonical key
    assert state.get("period") == PeriodValue(dp.ALL_HISTORY)  # this preset names no period
    # What the report then loads: the two no limit Hold'em hands, and nothing else.
    nl_holdem = hand_ids(fresh_db, limit_type="nl", big_blind=100) | hand_ids(fresh_db, limit_type="nl", big_blind=50)
    assert nl_holdem == {hand_id_of(fresh_db, 1), hand_id_of(fresh_db, 3)}
    # The two hands the preset leaves out are there: the pot limit Hold'em hand and the
    # Omaha Hi/Lo one, which is also pot limit at the same blinds.
    pot_limit = hand_ids(fresh_db, limit_type="pl", big_blind=100)
    assert len(pot_limit) == 2
    assert hand_id_of(fresh_db, 2) in pot_limit
    assert pot_limit & nl_holdem == set()  # no pot limit hand is selected by the preset


def test_a_relative_period_is_read_again_when_the_preset_is_used(report, bars, monkeypatch) -> None:
    """The window a shipped period covers is computed at use time, under the day start (#942)."""
    from datetime import datetime

    filters = report()
    filters.day_start = 4.0  # the poker day starts at 04:00
    selector = bars(filters)
    choose(selector, LAST_7)

    assert filters.date_preset.currentData() == dp.LAST_7_DAYS

    monkeypatch.setattr(filters, "_now", lambda: datetime(2026, 3, 10, 2, 0))
    window = filters.getDates()  # 02:00 belongs to the poker day of the 9th
    assert window == filters._state_window(filters.capture_state())
    assert filters.start_date.date().toPython().isoformat() == "2026-03-03"
    assert filters.end_date.date().toPython().isoformat() == "2026-03-09"

    monkeypatch.setattr(filters, "_now", lambda: datetime(2026, 3, 11, 2, 0))
    filters.getDates()
    assert filters.end_date.date().toPython().isoformat() == "2026-03-10"  # the next poker day


def test_the_shipped_names_follow_a_language_chosen_after_import(report, bars, tmp_path) -> None:
    """Reloading the selector is what translates: the catalogue itself holds message ids."""
    from fpdb_3_legacy import L10n, localized_formats

    previous_locale = localized_formats.get_format_locale()
    selector = bars(report())
    assert selector.combo.itemText(selector.combo.findData(NLHE)) == "No Limit Hold'em"

    config = tmp_path / "HUD_config.xml"
    config.write_text('<config><general ui_language="fr_FR"></general></config>')
    try:
        L10n.set_locale_translation(str(config))
        selector.reload()

        assert selector.combo.itemText(selector.combo.findData(NLHE)) == "Hold'em No Limit"
        assert selector.combo.itemText(selector.combo.findData(LAST_7)) == "7 derniers jours"
        assert selector.combo.itemText(1) == "Intégré"  # the group heading, translated too
    finally:
        import builtins

        builtins.__dict__.pop("_", None)
        localized_formats.set_format_locale(previous_locale)


def test_the_list_is_read_once_the_sidebar_knows_its_values(importer, fresh_db, tmp_path, qtbot) -> None:
    """The selector is built before the frames are filled, so it looks again at the end (#1090).

    A database holding Hold'em and no Omaha must not offer *Pot Limit Omaha*: when
    the selector is constructed there is no stake control yet, so every cash preset is
    still offered; only once the sidebar has read the database is the list right.
    """
    stake_hands.import_hands(importer, tmp_path, stake_hands.cash_hand(1, "nl", "0.50", "1.00"))
    filters = Filters(
        fresh_db,
        {"Games": True, "Limits": True, "Dates": True, "Presets": True, "UseType": "ring"},
    )
    qtbot.addWidget(filters)
    selector = filters.preset_bar

    assert rows(selector, BUILT_IN)
    assert NLHE in rows(selector, BUILT_IN)
    assert PLO not in rows(selector, BUILT_IN)  # this database holds no Omaha High hand


def two_game_heroes(importer, fresh_db, tmp_path, order: list[str]) -> str:
    """One Hold'em hand and one Omaha Hi/Lo hand, each with its own hero; returns the room.

    The hero cascade keeps only the games the chosen hero has played, so the two
    heroes see two different game lists -- which is what the shipped list has to
    follow (#1090).
    """
    room = fresh_db.config.get_supported_sites()[0]
    stake_hands.import_hands(
        importer,
        tmp_path,
        stake_hands.cash_hand(1, "nl", "0.50", "1.00").replace("Player1", "holdemhero"),
        stake_hands.omaha_hand().replace("Player1", "omahahero"),
    )
    fresh_db.config.set_hero_aliases(room, order)
    return room


def select_hero(filters: Filters, label: str) -> None:
    entries = [filters.heroList.itemText(index) for index in range(filters.heroList.count())]
    filters.heroList.setCurrentIndex(entries.index(label))
    filters.update_filters_for_hero()


def cash_report(qtbot, fresh_db) -> Filters:
    filters = Filters(
        fresh_db,
        {"Heroes": True, "Games": True, "Limits": True, "Dates": True, "Presets": True, "UseType": "ring"},
    )
    qtbot.addWidget(filters)
    return filters


def test_the_list_is_right_once_the_hero_cascade_has_run(importer, fresh_db, tmp_path, qtbot) -> None:
    """The default hero plays no Hold'em, so No Limit Hold'em is not offered at all.

    The selector is built before the hero cascade narrows the game boxes, so it has to
    read the list again afterwards: before that, every game the database holds is
    on offer and the preset looks applicable (#1090).
    """
    room = two_game_heroes(importer, fresh_db, tmp_path, ["omahahero", "holdemhero"])
    filters = cash_report(qtbot, fresh_db)
    selector = filters.preset_bar

    assert filters.heroList.currentText() == f"omahahero on {room}"
    assert "holdem" not in filters.capture_edit().options["games"]
    assert NLHE not in rows(selector, BUILT_IN)
    assert rows(selector, BUILT_IN)  # the period presets are still there


def test_changing_the_hero_reads_the_list_again(importer, fresh_db, tmp_path, qtbot) -> None:
    """A later hero change moves the game list, and the shipped list with it (#1090)."""
    room = two_game_heroes(importer, fresh_db, tmp_path, ["holdemhero", "omahahero"])
    filters = cash_report(qtbot, fresh_db)
    selector = filters.preset_bar

    assert NLHE in rows(selector, BUILT_IN)

    select_hero(filters, f"omahahero on {room}")
    assert "holdem" not in filters.capture_edit().options["games"]
    assert NLHE not in rows(selector, BUILT_IN)

    select_hero(filters, f"holdemhero on {room}")
    assert NLHE in rows(selector, BUILT_IN)


def test_a_tournament_preset_is_offered_where_a_tournament_report_is(qtbot, fresh_db) -> None:
    filters = Filters(
        fresh_db,
        {"Heroes": True, "Games": True, "TourneyFormat": True, "Dates": True, "UseType": "tour"},
    )
    qtbot.addWidget(filters)
    selector = make_bar(qtbot, filters, Store(), scope=Scope.TOURNAMENT)

    assert KNOCKOUTS in rows(selector, BUILT_IN)
    assert NLHE not in rows(selector, BUILT_IN)
    choose(selector, KNOCKOUTS)
    assert filters.tourneyFormat is not None
    assert filters.tourneyFormat.currentData() == "knockout"
    assert filters.date_preset.currentData() == dp.THIS_MONTH
