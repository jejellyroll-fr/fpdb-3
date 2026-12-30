"""What the eight reports show for the corpus, and that a refresh and an export agree (#1086).

Every report is measured on the same synthetic study built by :mod:`tools.report_corpus`:
two rooms, two game families per room, two currencies, a hero with several accounts and
three tournaments (one with its summary, two without). The expectations are the fixtures'
own arithmetic -- the blinds somebody posted, the bets they made, the pots they collected
-- so a change in a query or in the formatting shows up as a different number rather than
as a picture nobody compares.

What is deliberately not asserted here: pixel geometry (``test_report_matrix.py``) and the
hand viewers' hole-card rendering, which belongs to their own tests.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QDate, Qt

from fpdb_3_legacy import date_presets as dp
from tools import report_screens as screens
from tools.report_corpus import FIXTURES, build_corpus

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]

SIZE = (1280, 800)


@pytest.fixture(scope="module")
def corpus(tmp_path_factory: pytest.TempPathFactory):
    """One populated database for the whole module: importing it costs a couple of seconds."""
    return build_corpus(tmp_path_factory.mktemp("report-corpus"))


@pytest.fixture
def open_screen(corpus):
    """Open a report on the corpus, keep it alive for the test, and let it go afterwards."""
    opened: list[Any] = []

    def open_(name: str) -> Any:
        assembly = screens.assemble(name, corpus)
        assembly.show(*SIZE)
        opened.append(assembly)
        return assembly

    yield open_
    for assembly in opened:
        screens.close(assembly)


def _money(text: str) -> Decimal:
    """A displayed amount as a number, whatever symbol and separators the locale uses."""
    cleaned = "".join(character for character in text if character.isdigit() or character in ".,-")
    if "," in cleaned and "." in cleaned:
        # Whichever separator comes last is the decimal one: "1,234.50" or "1.234,50".
        if cleaned.rindex(".") > cleaned.rindex(","):
            cleaned = cleaned.replace(",", "")
        else:
            cleaned = cleaned.replace(".", "").replace(",", ".")
    elif "," in cleaned:
        head, _, tail = cleaned.rpartition(",")
        cleaned = cleaned.replace(",", "") if head and len(tail) == 3 else cleaned.replace(",", ".")
    return Decimal(cleaned.lstrip(",") or "0")


def _rows(assembly) -> list[dict[str, str]]:
    """The table's rows as ``{column: displayed text}``, in display order."""
    model = assembly.page.model
    headers = [model.headerData(column, Qt.Orientation.Horizontal) for column in range(model.columnCount())]
    return [
        {headers[column]: model.item(row, column).text() for column in range(model.columnCount())}
        for row in range(model.rowCount())
    ]


@pytest.mark.parametrize("name", sorted(screens.SCREENS))
def test_every_report_shows_fixture_results(name: str, open_screen) -> None:
    """Each report loads real widgets on the corpus and shows rows or a plotted series."""
    assembly = open_screen(name)
    assert assembly.results() is not None, f"{name} loaded nothing at all"
    assert assembly.popups == [], f"{name} reported an empty population: {assembly.popups}"

    measurement = screens.measure(assembly)
    assert not screens.stack_problems(assembly, measurement)


@pytest.mark.parametrize("name", sorted(screens.SCREENS))
def test_a_screen_counts_as_loaded_only_once_its_data_arrives(name: str, corpus) -> None:
    """Six of the eight reports own their results widget before they own a result.

    Waiting for that widget alone is what once measured and captured empty screens: Ring
    Player Stats builds its tabs, and the hand viewers their tables, in the constructor.
    The tools' readiness predicate has to tell the two states apart on every screen.
    """
    assembly = screens.assemble(name, corpus, load=False)
    try:
        assert not screens.is_loaded(assembly), f"{name} counted as loaded before its query ran"
        assert assembly.loaded is False
        screens.reload(assembly)
        assert assembly.loaded, f"{name} never reported its load: {assembly.popups}"
    finally:
        screens.close(assembly)


def test_every_capture_of_the_matrix_writes_its_own_file() -> None:
    """A full-matrix run once wrote every scale, theme and density to a single file.

    The state was appended to a stem that then had its suffix replaced, and the dot of
    ``1.25`` ate everything before it. The names are compared over the whole matrix rather
    than for one case, which is the run that silently lost 47 pictures.
    """
    from tools.render_report_screens import _file_stem

    states = [
        {"theme": theme, "density": density, "text_scale": scale, "labels": label, "sidebar": sidebar or None}
        for theme in ("light_teal.xml", "dark_teal.xml")
        for density in ("compact", "standard", "comfortable")
        for scale in (1.0, 1.25)
        for label in ("default", "long")
        for sidebar in (0, 240)
    ]
    stems = {_file_stem("graph viewer", state, 1280, 800) for state in states}

    assert len(stems) == len(states)
    assert "-1.25-" in _file_stem("graph viewer", {**states[0], "text_scale": 1.25}, 1024, 768)


@pytest.mark.parametrize("name", ["ring player stats", "hand viewer"])
def test_a_screenshot_shows_the_chips_of_the_population_it_loaded(name: str, corpus) -> None:
    """The geometry checks' fixed chips once sat above every screenshot.

    "Currency: USD" over a Net Profit in euros: the bar described a population the corpus
    does not hold. Without fixed chips the bar keeps what the load published -- the hero
    and nothing else, since every room, game and currency is selected -- and the manifest
    records that state as JSON next to the picture.
    """
    import json

    from tools.render_report_screens import _filter_state

    assembly = screens.assemble(name, corpus, chips=None)
    try:
        assembly.show(*SIZE)
        assert screens.shown_chips(assembly) == [chip.text for chip in assembly.page.filters.applied_chips()]
        assert not any(text in screens.shown_chips(assembly) for text, _criterion in screens.CHIPS[1:])
        state = _filter_state(assembly.page.filters)
        assert json.loads(json.dumps(state)) == state
        assert state["games"] == {"mode": "all", "values": []}
    finally:
        screens.close(assembly)


def test_the_geometry_checks_keep_their_fixed_chips(corpus) -> None:
    """Without an argument the bar still shows the chips the width budget is measured with."""
    assembly = screens.assemble("graph viewer", corpus)
    try:
        assert screens.shown_chips(assembly) == [text for text, _criterion in screens.CHIPS]
    finally:
        screens.close(assembly)


def test_the_hand_viewer_shows_one_row_per_fixture_hand(open_screen, corpus) -> None:
    """Three cash hands of the PokerStars account, with the pot and the net the files state."""
    assembly = open_screen("hand viewer")
    model = assembly.page.model
    columns = assembly.page.colnum
    assert model.rowCount() == 3

    shown = {}
    for row in range(model.rowCount()):
        hand_id = int(model.item(row, columns["HandId"]).text())
        cash = corpus.cash_by_id[hand_id]
        pot = _money(model.item(row, columns["Total Pot"]).text())
        net = _money(model.item(row, columns["Net"]).text())
        shown[hand_id] = (pot, net)
        assert pot == cash.pot, f"hand {cash.site_hand_no} shows pot {pot}, not the fixture's {cash.pot}"
        assert net == cash.hero_net, f"hand {cash.site_hand_no} shows net {net}, not the fixture's {cash.hero_net}"

    # The PokerStars hands whose hero is the account this room resolves: the .EU one is a
    # different room as far as the Hand Viewer is concerned, which is the resolution the
    # tournament reports below are checked against from the other side.
    assert set(shown) == {1, 3, 4}


def test_the_tournament_hand_viewer_shows_the_knockout_hand(open_screen, corpus) -> None:
    """One tournament hand, its pot in chips as the history prints it."""
    assembly = open_screen("tournament hand viewer")
    rows = _rows(assembly)
    assert len(rows) == 1
    assert _money(rows[0]["Total Pot"]) == Decimal("3020.00")
    assert _money(rows[0]["Net"]) == Decimal("1520.00")
    assert corpus.tourney_prizes["12345678"] is None  # no summary: the report shows "–" for it


def test_ring_player_stats_totals_match_the_dollar_hands(open_screen, corpus) -> None:
    """One row per game and stake, and a dashboard whose net is the sum of the hands."""
    assembly = open_screen("ring player stats")
    screens.select_currency(assembly.page.filters, "USD")
    assembly.page.refreshStats(None)
    screens.settle()

    table = assembly.page.table_tab.summary_table.model()
    rows = [
        (table.index(row, 0).data(), table.index(row, 1).data(), _money(table.index(row, 24).data()))
        for row in range(table.rowCount())
    ]
    # The PokerStars cash-out source posts a 0.10 big blind.
    source = (FIXTURES / "pokerstars/holdem/cashed_out.txt").read_text(encoding="utf-8")
    assert "($0.05/$0.10 USD)" in source
    assert next(hand for hand in corpus.cash_hands if hand.site_hand_no == "1000000000").limit == "0.05/0.10"
    assert rows == [
        ("NL Holdem PokerStars.COM USD 1", "2", Decimal("-97.00")),
        ("PL Omahahilo PokerStars.COM USD 1", "1", Decimal("37.00")),
        ("NL Holdem PokerStars.EU USD 0.10", "1", Decimal("8.80")),
    ]
    dashboard = assembly.page.dashboard_tab
    # -47.00 + 8.80 + 37.00 - 50.00, in dollars only.
    assert _money(dashboard.card_net.value_label.text()) == Decimal("-51.20")
    assert dashboard.card_hands.value_label.text() == "4"


def test_the_opponents_report_counts_the_fixture_hands(open_screen) -> None:
    """Twelve opponents across both rooms, each with the hands the fixtures give them."""
    assembly = open_screen("opponents report")
    rows = _rows(assembly)
    assert len(rows) == 12
    by_opponent: dict[str, list[str]] = {}
    for row in rows:
        by_opponent.setdefault(row["Opponent"], []).append(row["Hands vs hero"])
    # Player2 plays the 6-max hand, the all-in and the side pot; Player3 two of them.
    assert by_opponent["Player2"] == ["3", "1"]
    assert by_opponent["Player3"] == ["2"]
    assert sorted(by_opponent["Player4"]) == ["1"]


def test_the_session_viewer_groups_the_fixture_hands_into_sessions(open_screen) -> None:
    """Four sessions: the two Winamax hands are hours apart, the three PokerStars ones are not."""
    assembly = open_screen("session viewer")
    store = assembly.page.liststore
    # A session column is (width, title); the title is what the reader sees.
    columns = {title: index for index, (_width, title) in enumerate(assembly.page.columns)}
    sessions = [
        (store.item(row, columns["Hands"]).text(), store.item(row, columns["Profit"]).text())
        for row in range(store.rowCount())
    ]
    assert sessions == [("1", "+€2.00"), ("3", "-$60.00"), ("1", "+$8.80"), ("1", "-€0.02")]


def test_the_graph_viewer_plots_the_hero_net_hand_by_hand(open_screen, corpus) -> None:
    """The cumulative series ends on the hero's net over the hands it read."""
    assembly = open_screen("graph viewer")
    screens.select_currency(assembly.page.filters, "USD")
    screens.reload(assembly)

    series = [float(value) for value in assembly.page.plot_widget.listDataItems()[0].getData()[1]]
    assert series == [0.0, -47.0, -10.0, -60.0, -51.2]
    assert Decimal(str(series[-1])) == corpus.hero_net["USD"]


def test_the_tournament_reports_show_the_fixture_tournaments(open_screen, corpus) -> None:
    """Two PokerStars tournaments: the summary's prize, and one whose summary never came."""
    assembly = open_screen("tournament player stats")
    model = assembly.page.model
    assert model.rowCount() == 2
    # 45.00 prize - 11.00 buy-in and fee.
    assert _money(assembly.page.card_net.value.text()) == Decimal("34.00")
    assert "ROI 309.09%" in assembly.page.totals_label.text()
    assert corpus.tourney_prizes["123456789"] == Decimal("45.00")

    graph = open_screen("tournament graph viewer")
    series = [float(value) for value in graph.page.plot_widget.listDataItems()[0].getData()[1]]
    # The second tournament has no summary, so its profit cannot be plotted.
    assert corpus.tourney_prizes["12345678"] is None
    assert series == [34.0]


def test_a_refresh_repeats_the_same_rows(open_screen) -> None:
    """Applying the same filters again is not a different report."""
    assembly = open_screen("tournament player stats")
    before = [_rows(assembly)]
    screens.reload(assembly)
    after = _rows(assembly)
    assert after == before[0]


def test_the_export_of_a_table_is_the_rows_on_screen(open_screen, tmp_path: Path) -> None:
    """Exporting the Hand Viewer writes the rows it displays, hand id and money included."""
    from fpdb_3_legacy.table_export import write_table

    assembly = open_screen("hand viewer")
    target = tmp_path / "hands.csv"
    write_table(assembly.page.view, target, delimiter=",")

    lines = target.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1 + assembly.page.model.rowCount()
    # The export writes raw values, so the money is unformatted; the hand is the one the
    # fixture printed, and the net is the one its arithmetic gives.
    assert "1234567890" in lines[1]
    assert ",95," in lines[1]
    assert ",-47," in lines[1]


def test_the_graph_viewer_exports_the_plot_it_drew(open_screen, tmp_path: Path, monkeypatch) -> None:
    """The export button writes a picture of the same canvas, not an empty file."""
    assembly = open_screen("graph viewer")
    path = tmp_path / "chosen-graph.png"
    monkeypatch.setattr(
        "fpdb_3_legacy.GuiGraphViewer.QFileDialog.getSaveFileName",
        lambda *_: (str(path), "PNG images (*.png)"),
    )
    monkeypatch.setattr("fpdb_3_legacy.GuiGraphViewer.QMessageBox.information", lambda *_: None)
    assembly.page.exportGraph()

    assert path.exists(), "the export wrote nothing to its chosen path"
    assert path.stat().st_size > 1000
    assert path.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_a_load_with_no_matching_population_keeps_the_layout(open_screen) -> None:
    """Valid filters, an empty population: the report says so and keeps its bar honest.

    The population has to be empty because a query matched nothing, not because the filters
    resolve nobody: the second case runs no query at all, so it keeps the previous canvas
    and its chips (#1087, ``test_report_consistency.py``).
    """
    assembly = open_screen("graph viewer")
    filters = assembly.page.filters
    filters.date_preset.setCurrentIndex(filters.date_preset.findData(dp.CUSTOM))
    filters.start_date.setDate(QDate(2020, 1, 1))
    filters.end_date.setDate(QDate(2020, 1, 31))
    filters._sync_date_preset()  # pylint: disable=protected-access
    screens.reload(assembly)

    assert assembly.popups, "the report loaded no data and said nothing"
    assert assembly.page.plot_widget is None
    measurement = screens.measure(assembly)
    assert not screens.stack_problems(assembly, measurement)
    assert measurement.bar_height == measurement.bar_content_height
    assert measurement.gap_below_content >= 0, "the empty report gave the bar the height of its own pane"
