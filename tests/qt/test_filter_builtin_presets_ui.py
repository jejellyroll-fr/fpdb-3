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
    bar = bars(report())

    assert bar.combo.itemText(0) == "No preset"
    assert bar.combo.itemText(1) == "Built-in"  # a heading, not a preset
    assert bar.combo.itemData(1) is None
    assert bar.combo.model().item(1).flags() == Qt.ItemFlag.NoItemFlags
    assert bar.combo.model().item(1).font().bold()  # drawn apart from the values under it
    assert not bar.combo.model().item(2).font().bold()
    assert NLHE in rows(bar, BUILT_IN) and PLO in rows(bar, BUILT_IN)
    assert rows(bar, MINE) == []  # nothing saved yet, and no heading for an empty list
    assert "My presets" not in [bar.combo.itemText(index) for index in range(bar.combo.count())]
    assert bar.actions_by_name["copy"].isEnabled() is False  # no preset is chosen yet


def test_the_user_list_gets_its_own_heading_once_something_is_saved(report, bars) -> None:
    bar = bars(report())
    bar.answers.append("My own")
    bar.save_as()

    headings = [bar.combo.itemText(index) for index in range(bar.combo.count())]
    assert headings.index("Built-in") < headings.index("My presets")
    assert len(rows(bar, MINE)) == 1
    assert bar.combo.itemData(headings.index("My presets")) is None  # a heading carries no id
    assert bar.combo.findData("builtin:cash:nlhe") > 0  # and the shipped entries keep theirs


def test_a_shipped_preset_is_named_and_described_for_the_reader(report, bars) -> None:
    bar = bars(report())
    index = bar.combo.findData(NLHE)

    assert bar.combo.itemText(index) == display_name(CATALOGUE[3])
    assert bar.combo.itemData(index, Qt.ItemDataRole.ToolTipRole) == display_description(CATALOGUE[3])


# Choosing one sets the sidebar, and loads nothing (#1087, #1089, #1090).


def test_choosing_a_shipped_preset_applies_its_values_and_queries_nothing(report, bars) -> None:
    filters = report(stakes=True)
    loads: list[int] = []
    filters.display["Button2"] = True
    filters.Button2 = type("B", (), {"click": lambda self: loads.append(1)})()  # type: ignore[assignment]
    bar = bars(filters)

    choose(bar, NLHE)

    assert checked(filters.cbGames) == ["holdem"]
    assert checked(filters.cbLimits) == ["100nl"]
    assert not loads
    assert bar.notice.text().startswith("Will apply:")
    assert "Games" in bar.notice.text() and "Stakes" in bar.notice.text()


def test_a_field_the_report_cannot_show_is_named_before_it_is_applied(report, bars) -> None:
    """A cash preset still applies on a screen with no stakes control, and says so (#1089)."""
    filters = report()  # no stakes control at all
    bar = bars(filters)

    assert NLHE in rows(bar, BUILT_IN)
    choose(bar, NLHE)

    assert "Not available in this report: Stakes" in bar.notice.text()
    assert checked(filters.cbGames) == ["holdem"]


def test_a_heading_is_not_a_preset_and_choosing_it_changes_nothing(report, bars) -> None:
    filters = report(stakes=True)
    bar = bars(filters)
    choose(bar, PLO)
    before = checked(filters.cbGames)

    heading = [index for index in range(bar.combo.count()) if bar.combo.itemText(index) == "Built-in"][0]
    bar.combo.setCurrentIndex(heading)
    bar._chosen(heading)

    assert checked(filters.cbGames) == before
    assert bar.combo.currentData() == PLO  # the selector goes back to what it showed
    assert bar.selected() is not None


# A shipped preset is read-only: the way to edit one is to save a copy (#1090).


def test_a_shipped_preset_offers_only_the_actions_that_cannot_change_it(report, bars) -> None:
    bar = bars(report())
    choose(bar, NLHE)

    for key in ("update", "rename", "duplicate", "delete"):
        assert bar.actions_by_name[key].isEnabled() is False, key
    for key in ("preview", "detach", "copy", "save"):
        assert bar.actions_by_name[key].isEnabled() is True, key


def test_the_read_only_actions_do_nothing_on_a_shipped_preset(report, bars, store) -> None:
    bar = bars(report(stakes=True))
    choose(bar, NLHE)
    bar.answers.append("Renamed")

    bar.update_selected()
    bar.rename_selected()
    bar.duplicate_selected()
    bar.delete_selected()

    assert store.raw is None and store.writes == 0
    assert bar.answers == ["Renamed"]  # none of them even asked for a name


def test_a_saved_preset_keeps_the_actions_it_always_had(report, bars) -> None:
    bar = bars(report())
    bar.answers.append("Mine")
    bar.save_as()

    for key in ("update", "rename", "duplicate", "delete", "preview", "detach"):
        assert bar.actions_by_name[key].isEnabled() is True, key
    assert bar.actions_by_name["copy"].isEnabled() is False  # a copy is of a shipped preset


def test_save_as_a_custom_copy_writes_one_preset_of_the_users(report, bars, store) -> None:
    filters = report(stakes=True)
    bar = bars(filters)
    choose(bar, NLHE)
    bar.answers.append("My NLHE")
    bar.save_copy()

    document = json.loads(store.raw)
    assert [preset["name"] for preset in document["presets"]] == ["My NLHE"]
    assert document["presets"][0]["criteria"] == {
        "games": {"mode": "subset", "values": ["holdem"]},
        "stakes": {"mode": "subset", "values": ["100nl"]},
    }
    assert bar.combo.currentData() == document["presets"][0]["id"]
    assert rows(bar, MINE) == [document["presets"][0]["id"]]
    assert "copy of a built-in preset" in bar.notice.text()
    # The catalogue is not a store: the copy is the only thing written.
    assert len(document["presets"]) == 1


def test_a_copy_never_replaces_a_preset_of_the_same_name(report, bars, store) -> None:
    bar = bars(report(stakes=True))
    bar.answers.append("No Limit Hold'em")
    bar.save_as()  # the user's own preset, called what the shipped one is called
    written, writes = store.raw, store.writes

    choose(bar, NLHE)
    bar.answers.append("No Limit Hold'em")
    bar.save_copy()

    assert store.raw == written and store.writes == writes  # untouched, not replaced
    assert bar.messages and "already exists" in bar.messages[-1]


def test_a_copy_that_is_cancelled_writes_nothing(report, bars, store) -> None:
    bar = bars(report(stakes=True))
    choose(bar, NLHE)
    bar.answers.append(None)  # the name dialog was cancelled

    bar.save_copy()

    assert store.raw is None and store.writes == 0


def test_a_copy_holds_only_the_criteria_the_screen_shows(report, bars, store) -> None:
    """The #1085 rule, for a copy: a screen with no stakes control writes no stake (#1090)."""
    bar = bars(report())  # games, dates, no limits
    choose(bar, NLHE)
    bar.answers.append("From the graph viewer")
    bar.save_copy()

    criteria = json.loads(store.raw)["presets"][0]["criteria"]
    assert criteria == {"games": {"mode": "subset", "values": ["holdem"]}}


# Nothing is created at startup, and a clean or upgraded configuration is left as it is.


def test_a_clean_configuration_gets_the_shipped_list_and_no_document(report, bars, store) -> None:
    bar = bars(report())

    assert rows(bar, BUILT_IN)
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
    bar = make_bar(qtbot, report(), store)

    assert rows(bar, MINE) == ["0123456789ab"]
    assert NLHE in rows(bar, BUILT_IN)
    assert json.loads(store.raw) == saved and store.writes == 0


def test_repeat_startup_adds_no_copy_and_writes_nothing(report, qtbot, store) -> None:
    """The trap the catalogue deliberately avoids: a shipped preset is not created (#1090)."""
    listings = []
    for _ in range(3):
        bar = make_bar(qtbot, report(stakes=True), store)
        listings.append([bar.combo.itemText(index) for index in range(bar.combo.count())])
        bar.deleteLater()

    assert listings[0] == listings[1] == listings[2]
    assert store.raw is None and store.writes == 0


def test_deleting_a_copy_does_not_bring_it_back(report, bars, store) -> None:
    bar = bars(report(stakes=True))
    choose(bar, NLHE)
    bar.answers.append("My NLHE")
    bar.save_copy()
    bar.delete_selected()

    assert rows(bar, MINE) == []
    assert json.loads(store.raw)["presets"] == []  # gone, and no copy recreated
    assert NLHE in rows(bar, BUILT_IN)  # the shipped one is still offered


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
    bar = make_bar(qtbot, filters, Store())

    assert PLO not in rows(bar, BUILT_IN)  # this database holds no Omaha High hand
    assert NLHE in rows(bar, BUILT_IN)

    choose(bar, NLHE)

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
    bar = bars(filters)
    choose(bar, LAST_7)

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
    bar = bars(report())
    assert bar.combo.itemText(bar.combo.findData(NLHE)) == "No Limit Hold'em"

    config = tmp_path / "HUD_config.xml"
    config.write_text('<config><general ui_language="fr_FR"></general></config>')
    try:
        L10n.set_locale_translation(str(config))
        bar.reload()

        assert bar.combo.itemText(bar.combo.findData(NLHE)) == "Hold'em No Limit"
        assert bar.combo.itemText(bar.combo.findData(LAST_7)) == "7 derniers jours"
        assert bar.combo.itemText(1) == "Intégré"  # the group heading, translated too
    finally:
        import builtins

        builtins.__dict__.pop("_", None)
        localized_formats.set_format_locale(previous_locale)


def test_the_list_is_read_once_the_sidebar_knows_its_values(importer, fresh_db, tmp_path, qtbot) -> None:
    """The bar is built before the frames are filled, so it looks again at the end (#1090).

    A database holding Hold'em and no Omaha must not offer *Pot Limit Omaha*: when
    the bar is constructed there is no stake control yet, so every cash preset is
    still offered; only once the sidebar has read the database is the list right.
    """
    stake_hands.import_hands(importer, tmp_path, stake_hands.cash_hand(1, "nl", "0.50", "1.00"))
    filters = Filters(
        fresh_db,
        {"Games": True, "Limits": True, "Dates": True, "Presets": True, "UseType": "ring"},
    )
    qtbot.addWidget(filters)
    bar = filters.preset_bar

    assert rows(bar, BUILT_IN)
    assert NLHE in rows(bar, BUILT_IN)
    assert PLO not in rows(bar, BUILT_IN)  # this database holds no Omaha High hand


def test_a_tournament_preset_is_offered_where_a_tournament_report_is(qtbot, fresh_db) -> None:
    filters = Filters(
        fresh_db,
        {"Heroes": True, "Games": True, "TourneyFormat": True, "Dates": True, "UseType": "tour"},
    )
    qtbot.addWidget(filters)
    bar = make_bar(qtbot, filters, Store(), scope=Scope.TOURNAMENT)

    assert KNOCKOUTS in rows(bar, BUILT_IN)
    assert NLHE not in rows(bar, BUILT_IN)
    choose(bar, KNOCKOUTS)
    assert filters.tourneyFormat is not None
    assert filters.tourneyFormat.currentData() == "knockout"
    assert filters.date_preset.currentData() == dp.THIS_MONTH
