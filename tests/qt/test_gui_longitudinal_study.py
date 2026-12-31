"""Offscreen UI checks for the longitudinal study panel (#1062, UI tranche).

The panel is read-only and local: these tests drive the real widgets against
the shared synthetic corpus and assert what the user sees -- the hand-checked
report figures, the chart geometry, the export files, and the consent gate
surfacing the module's refusal in the status line.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path

import pytest
from PySide6.QtCore import QDate, QDateTime, Qt, QTime
from PySide6.QtGui import QColor, QPalette

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.GuiLongitudinalStudy import GuiLongitudinalStudy, QuotesChartWidget, WindowEditor, _month_bounds
from fpdb_3_legacy.localized_formats import format_currency, get_format_locale, set_format_locale
from fpdb_3_legacy.longitudinal_curve_widget import sample_details
from fpdb_3_legacy.longitudinal_curves import SessionSample
from fpdb_3_legacy.longitudinal_summary import LongitudinalSummary
from fpdb_3_legacy.research_export import verify_manifest
from fpdb_3_legacy.research_longitudinal import Window
from fpdb_3_legacy.research_longitudinal_paired import PairedConsent, compare_paired
from fpdb_3_legacy.research_longitudinal_series import SessionQuote
from tests.helpers import analytics_golden as golden
from tests.test_research_longitudinal import seed_longitudinal_corpus

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


def _qdatetime(year: int, month: int, day: int, hour: int = 0, minute: int = 0) -> QDateTime:
    return QDateTime(QDate(year, month, day), QTime(hour, minute))


def _set_window(editor: WindowEditor, start: QDateTime, end: QDateTime) -> None:
    editor.calendar_checkbox.setChecked(True)
    editor.start_edit.setDateTime(start)
    editor.end_edit.setDateTime(end)


@pytest.fixture(scope="module")
def study_db(tmp_path_factory) -> Database:
    """A throwaway SQLite holding the shared synthetic longitudinal corpus."""
    tmp = tmp_path_factory.mktemp("longitudinal-gui")
    config = golden.build_config(tmp)
    db = Database(config)
    db.recreate_tables()
    seed_longitudinal_corpus(db.get_cursor(), "?")
    db.commit()
    return db


def _panel(db: Database, qtbot) -> GuiLongitudinalStudy:
    panel = GuiLongitudinalStudy(None, None, None, db=db)
    qtbot.addWidget(panel)
    return panel


def _quote(number: int, open_bb: float, close_bb: float, high_bb: float, low_bb: float) -> SessionQuote:
    return SessionQuote(
        number=number,
        start=datetime(2026, 3, 1, 10, 0),
        end=datetime(2026, 3, 1, 10, 30),
        hands=5,
        open_bb=open_bb,
        high_bb=high_bb,
        low_bb=low_bb,
        close_bb=close_bb,
        profit_bb=close_bb - open_bb,
    )


# ---------------------------------------------------------------------------
# The quotes chart: pure geometry plus an offscreen paint.
# ---------------------------------------------------------------------------


def test_the_chart_geometry_is_pure_and_rising_is_flagged(qtbot) -> None:
    chart = QuotesChartWidget()
    qtbot.addWidget(chart)
    chart.resize(640, 320)
    chart.set_quotes([_quote(1, 0.0, 5.0, 5.0, 0.0), _quote(2, 5.0, 3.5, 5.0, 3.0)])

    geometry = chart.candle_geometry()
    assert len(geometry) == 2
    assert [candle.rising for candle in geometry] == [True, False]
    first, second = geometry
    assert first.body.height() > 0 and second.body.height() > 0
    assert first.wick_top <= first.body.top()
    assert first.wick_bottom >= first.body.bottom()
    # The second candle sits to the right of the first.
    assert second.body.left() > first.body.left()


def test_the_chart_paints_offscreen_and_handles_empty(qtbot) -> None:
    chart = QuotesChartWidget()
    qtbot.addWidget(chart)
    chart.resize(640, 320)

    empty = chart.grab().toImage()
    assert not empty.isNull()
    assert empty.deviceIndependentSize().width() == 640
    assert empty.deviceIndependentSize().height() == 320
    assert not chart.candle_geometry()

    chart.set_quotes([_quote(1, 0.0, 5.0, 5.0, 0.0), _quote(2, 5.0, 3.5, 5.0, 3.0)])
    painted = chart.grab().toImage()
    assert not painted.isNull()
    assert painted.deviceIndependentSize().width() == 640
    assert painted.deviceIndependentSize().height() == 320

    chart.clear()
    assert not chart.candle_geometry()


def test_the_chart_skips_sessions_without_bb_figures(qtbot) -> None:
    chart = QuotesChartWidget()
    qtbot.addWidget(chart)
    chart.resize(640, 320)
    null_quote = SessionQuote(
        number=1,
        start=datetime(2026, 3, 1, 10, 0),
        end=datetime(2026, 3, 1, 10, 30),
        hands=2,
        open_bb=None,
        high_bb=None,
        low_bb=None,
        close_bb=None,
        profit_bb=None,
    )
    chart.set_quotes([null_quote, _quote(2, 0.0, 1.0, 1.0, 0.0)])

    first, second = chart.candle_geometry()
    assert first.body is None
    assert second.number == 2 and second.body is not None


def test_candles_keep_missing_ordinals_and_support_pointer_and_keyboard(qtbot):
    chart = QuotesChartWidget()
    qtbot.addWidget(chart)
    chart.resize(800, 240)
    chart.show()
    base = _quote(8, 125, 205, 225, 74)
    quotes = [replace(base, number=1, open_bb=None, close_bb=None),
              replace(base, number=2, high_bb=None, low_bb=None),
              replace(base, number=3, open_bb=None, close_bb=None),
              replace(base, number=4, close_bb=125),
              replace(base, number=5, open_bb=None, close_bb=None)]
    chart.set_quotes(quotes)
    geometry = chart.candle_geometry()
    assert [c.number for c in geometry] == [1, 2, 3, 4, 5]
    assert geometry[0].body is None and geometry[2].body is None and geometry[4].body is None
    assert geometry[1].wick_top is None and geometry[1].wick_bottom is None
    assert geometry[3].flat
    selected = []
    chart.sessionSelected.connect(selected.append)
    qtbot.mouseClick(chart, Qt.MouseButton.LeftButton, pos=geometry[2].slot.center().toPoint())
    assert selected[-1] == 3
    qtbot.keyClick(chart, Qt.Key.Key_Right)
    assert selected[-1] == 4
    qtbot.keyClick(chart, Qt.Key.Key_Right)
    qtbot.keyClick(chart, Qt.Key.Key_Right)
    assert selected[-1] == 5
    qtbot.mouseMove(chart, pos=geometry[1].slot.center().toPoint())
    assert selected[-1] == 2
    chart.resize(500, 220)
    assert chart.session_at(chart.candle_geometry()[1].slot.center()) == 2
    assert not chart.grab().isNull()
    chart.set_quotes([replace(base, number=n) for n in range(1, 501)])
    assert len(chart.candle_geometry()) == 500
    assert chart.session_at(chart.candle_geometry()[-1].slot.center()) == 500


def test_session_details_preserve_observed_values_and_unknown_stakes():
    quote = _quote(8, 125, 205, 225, 74)
    quote = replace(quote, hands=500, profit_bb=80)
    sample = SessionSample("B", quote, (1,), 205, profit_bb=80, stake_status="mixed")
    detail = sample_details(sample)
    for value in ("B", "8", "500", "125.00", "225.00", "74.00", "205.00", "+80.00", "Mixed"):
        assert value in detail
    missing = replace(sample, quote=replace(quote, high_bb=None, low_bb=None), stake_status="unknown")
    assert "High Unavailable" in sample_details(missing)
    assert "Low Unavailable" in sample_details(missing)
    assert "Unknown" in sample_details(missing)


# ---------------------------------------------------------------------------
# The window editor.
# ---------------------------------------------------------------------------


def test_the_window_editor_builds_the_window_contract(qtbot) -> None:
    editor = WindowEditor("Window")
    qtbot.addWidget(editor)

    assert editor.window() == Window()  # neither bound checked: whole history

    _set_window(editor, _qdatetime(2026, 3, 1), _qdatetime(2026, 3, 2))
    window = editor.window()
    assert window.start == datetime(2026, 3, 1)
    assert window.end == datetime(2026, 3, 2)
    assert window.hand_count is None

    editor.hands_checkbox.setChecked(True)
    editor.hands_spin.setValue(5)
    assert editor.window().hand_count == 5

    # An impossible pair is refused by Window itself.
    editor.start_edit.setDateTime(_qdatetime(2026, 3, 3))
    editor.end_edit.setDateTime(_qdatetime(2026, 3, 2))
    with pytest.raises(ValueError, match="start < end"):
        editor.window()


def test_the_calendar_toggle_repairs_an_inverted_pair(qtbot) -> None:
    editor = WindowEditor("Window")
    qtbot.addWidget(editor)
    editor.start_edit.setDateTime(_qdatetime(2026, 3, 5))
    editor.end_edit.setDateTime(_qdatetime(2026, 3, 2))

    editor.calendar_checkbox.setChecked(True)

    assert editor.end_edit.dateTime() > editor.start_edit.dateTime()
    assert editor.window().start < editor.window().end


@pytest.mark.parametrize(("anchor", "offset", "expected"), [
    (date(2025, 1, 15), -1, (date(2024, 12, 1), date(2024, 12, 31))),
    (date(2024, 3, 10), -1, (date(2024, 2, 1), date(2024, 2, 29))),
    (date(2025, 3, 10), -1, (date(2025, 2, 1), date(2025, 2, 28))),
])
def test_month_presets_cross_calendar_boundaries(anchor, offset, expected):
    assert _month_bounds(anchor, offset) == expected


def test_inclusive_dates_build_half_open_window_and_restore(qtbot):
    editor = WindowEditor("Window")
    qtbot.addWidget(editor)
    editor.set_calendar_dates(date(2024, 2, 28), date(2024, 2, 29))
    editor.hands_checkbox.setChecked(True)
    editor.hands_spin.setValue(7)
    draft = editor.selection()
    assert editor.window() == Window(datetime(2024, 2, 28), datetime(2024, 3, 1), 7)
    editor.inclusive_checkbox.setChecked(False)
    editor.restore(draft)
    assert editor.window() == Window(datetime(2024, 2, 28), datetime(2024, 3, 1), 7)


def test_single_inclusive_day_does_not_expand_on_enable(qtbot):
    editor = WindowEditor("Window")
    qtbot.addWidget(editor)
    editor.set_calendar_dates(date(2026, 3, 1), date(2026, 3, 1))
    assert editor.window() == Window(datetime(2026, 3, 1), datetime(2026, 3, 2))


def test_player_homonyms_require_explicit_room_and_revoke_consent(qtbot, study_db):
    cursor = study_db.get_cursor()
    cursor.execute("INSERT INTO Sites (id, name, code) VALUES (?, ?, ?)", (1001, "OtherSynth", "OS"))
    cursor.execute("INSERT INTO Players (id, name, siteId) VALUES (?, ?, ?)", (1001, "Hero", 1001))
    try:
        panel = _panel(study_db, qtbot)
        panel.study_mode.setCurrentIndex(1)
        panel.player_edit.setFocus()
        qtbot.keyClicks(panel.player_edit, "Hero")
        assert panel.player_choice.count() == 3
        assert "Several rooms" in panel.coverage_label.text()
        with pytest.raises(ValueError, match="one identity"):
            panel._filters()
        indices = {panel.player_choice.itemData(i).player_id: i for i in range(1, panel.player_choice.count())}
        panel.player_choice.setCurrentIndex(indices[1])
        assert panel._filters() == {"player_id": [1]}
        assert "2026-03-01" in panel.coverage_label.text()
        panel.consent_checkbox.setChecked(True)
        panel.consent_statement.setText("Synthetic consent")
        panel.player_choice.setCurrentIndex(indices[1001])
        assert panel._filters() == {"player_id": [1001]}
        assert not panel.consent_checkbox.isChecked()
        assert not panel.consent_statement.text()
        assert "No observed dates" in panel.coverage_label.text()
    finally:
        study_db.rollback()


def test_paired_periods_are_bounded_and_do_not_overlap(qtbot, study_db):
    panel = _panel(study_db, qtbot)
    panel.study_mode.setCurrentIndex(1)
    panel.player_edit.setText("Hero")
    panel.compare_button.click()
    assert "bounded" in panel.paired_status_label.text()
    panel.before_editor.set_calendar_dates(date(2026, 3, 1), date(2026, 3, 2))
    panel.after_editor.set_calendar_dates(date(2026, 3, 2), date(2026, 3, 3))
    panel.consent_checkbox.setChecked(True)
    panel.compare_button.click()
    assert "overlap" in panel.paired_status_label.text()
    panel.after_editor.set_calendar_dates(date(2026, 3, 3), date(2026, 3, 4))
    assert not panel.consent_checkbox.isChecked()
    panel.consent_checkbox.setChecked(True)
    panel.compare_button.click()
    assert "Delta" in panel.paired_result_label.text()


def test_observed_month_preset_selects_adjacent_periods_without_consent(qtbot, study_db, monkeypatch):
    import fpdb_3_legacy.GuiLongitudinalStudy as gui

    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 30, tzinfo=tz)

    monkeypatch.setattr(gui, "datetime", FixedDateTime)
    panel = _panel(study_db, qtbot)
    panel.study_mode.setCurrentIndex(1)
    panel.player_edit.setText("Hero")
    panel.consent_checkbox.setChecked(True)
    panel.month_preset.click()
    assert panel.before_editor.window() == Window(datetime(2026, 2, 1), datetime(2026, 3, 1))
    assert panel.after_editor.window() == Window(datetime(2026, 3, 1), datetime(2026, 4, 1))
    assert not panel.consent_checkbox.isChecked()


def test_summary_renders_signed_delta_and_withholds_incompatible_money(qtbot, study_db):
    comparison = compare_paired(
        study_db, {"player": ["Hero"]}, Window(datetime(2026, 3, 1), datetime(2026, 3, 2)),
        Window(datetime(2026, 3, 2), datetime(2026, 3, 4)), consent=PairedConsent(True, "Synthetic"),
    )
    a = replace(comparison.before, hands=10000, sessions=20, bb_per_100=3.2, profit_minor=3200, currency="EUR")
    b = replace(comparison.after, hands=12000, sessions=24, bb_per_100=6.4, profit_minor=15600, currency="EUR")
    comparison = replace(comparison, before=a, after=b, delta_bb_per_100=3.2)
    summary = LongitudinalSummary()
    qtbot.addWidget(summary)
    summary.show_comparison(comparison)
    assert [summary.item(3, col).text() for col in (1, 2, 3)] == ["3.20", "6.40", "+3.20"]
    assert summary.item(4, 1).text() == format_currency(32, "EUR", show_plus=True)
    assert summary.item(4, 2).text() == format_currency(156, "EUR", show_plus=True)
    assert summary.item(0, 3).text() == "+2,000"
    summary.show_comparison(replace(comparison, after=replace(b, currency="USD", bb_per_100=-1),
                                    delta_bb_per_100=-4.2))
    assert summary.item(3, 3).text() == "-4.20"
    assert summary.item(4, 3).text() == "Withheld"
    summary.show_comparison(replace(comparison, after=replace(b, profit_minor=None, currency=None, bb_per_100=0),
                                    delta_bb_per_100=-3.2))
    assert summary.item(3, 2).text() == "0.00"
    assert summary.item(4, 2).text() == "Withheld"
    assert summary.item(4, 3).text() == "Withheld"
    locale = get_format_locale()
    try:
        set_format_locale("fr_FR")
        summary.show_comparison(comparison)
        assert summary.item(3, 3).text() == "+3,20"
        assert summary.accessibleName()
    finally:
        set_format_locale(locale)
    summary.clear_comparison()
    assert summary.item(3, 3) is None


@pytest.mark.parametrize("size", [(1366, 768), (1920, 1080)])
def test_comparison_summary_stays_above_controls_without_requeries(qtbot, study_db, monkeypatch, size):
    import fpdb_3_legacy.GuiLongitudinalStudy as gui

    calls = []
    compare = gui.compare_paired_with_series

    def counted(*args, **kwargs):
        calls.append(1)
        return compare(*args, **kwargs)

    monkeypatch.setattr(gui, "compare_paired_with_series", counted)
    panel = _panel(study_db, qtbot)
    panel.resize(*size)
    panel.show()
    panel.study_mode.setCurrentIndex(1)
    panel.player_edit.setText("Hero")
    panel.before_editor.set_calendar_dates(date(2026, 3, 1), date(2026, 3, 1))
    panel.after_editor.set_calendar_dates(date(2026, 3, 2), date(2026, 3, 3))
    panel.consent_checkbox.setChecked(True)
    panel.compare_button.click()
    qtbot.wait(20)
    assert panel.paired_summary.isVisible(), panel.paired_status_label.text()
    assert not panel.paired_controls.isVisible()
    assert panel.study_scroll.verticalScrollBar().value() == 0
    assert panel.paired_summary.mapTo(panel, panel.paired_summary.rect().bottomLeft()).y() < size[1]
    panel.selection_toggle.setChecked(True)
    panel.selection_toggle.setChecked(False)
    selector = panel.paired_curves.selector
    assert selector.count() == len(panel.paired_curves.curves.before) + len(panel.paired_curves.curves.after)
    selector.setCurrentIndex(selector.count() - 1)
    assert selector.currentData()[0] == "B"
    assert not panel.paired_curves.plot.grab().isNull()
    panel.setStyleSheet("QLabel { color: #333333; }")
    qtbot.wait(10)
    assert calls == [1]
    panel.after_editor.hands_checkbox.setChecked(True)
    assert panel.paired_summary.isHidden()
    assert not panel.paired_curves.curves.before
    assert not panel.paired_export_button.isEnabled()


def test_paired_export_requires_current_comparison_after_directory_dialog(qtbot, study_db, tmp_path, monkeypatch):
    import fpdb_3_legacy.GuiLongitudinalStudy as gui

    panel = _panel(study_db, qtbot)
    panel.study_mode.setCurrentIndex(1)
    panel.player_edit.setText("Hero")
    panel.before_editor.set_calendar_dates(date(2026, 3, 1), date(2026, 3, 1))
    panel.after_editor.set_calendar_dates(date(2026, 3, 2), date(2026, 3, 3))
    panel.consent_checkbox.setChecked(True)
    panel.compare_button.click()
    assert panel.paired_export_button.isEnabled(), panel.paired_status_label.text()
    monkeypatch.setattr(gui.QFileDialog, "getExistingDirectory", lambda *args: "")
    panel.paired_export_button.click()
    assert not list(tmp_path.iterdir())
    monkeypatch.setattr(gui.QFileDialog, "getExistingDirectory", lambda *args: str(tmp_path))
    panel.paired_export_button.click()
    assert "sha256:" in panel.paired_export_status.text()
    assert len(list(tmp_path.iterdir())) == 2
    writes = []
    monkeypatch.setattr(gui, "export_paired", lambda *args, **kwargs: writes.append(1))

    def change_selection(*args):
        panel.consent_checkbox.setChecked(False)
        return str(tmp_path)

    monkeypatch.setattr(gui.QFileDialog, "getExistingDirectory", change_selection)
    panel.paired_export_button.click()
    assert not writes


def test_interval_plot_has_keyboard_help_and_text_in_high_contrast(qtbot, study_db):
    panel = _panel(study_db, qtbot)
    panel.resize(1366, 768)
    panel.show()
    panel.study_mode.setCurrentIndex(1)
    panel.player_edit.setText("Hero")
    panel.before_editor.set_calendar_dates(date(2026, 3, 1), date(2026, 3, 1))
    panel.after_editor.set_calendar_dates(date(2026, 3, 2), date(2026, 3, 3))
    panel.consent_checkbox.setChecked(True)
    panel.compare_button.click()
    intervals = panel.paired_intervals
    assert len(intervals.plot.rows) == 3
    assert "B − A" in intervals.values.text()
    assert intervals.plot.accessibleDescription() and intervals.plot.accessibleName()
    palette = intervals.plot.palette()
    palette.setColor(QPalette.ColorRole.Window, QColor("black"))
    palette.setColor(QPalette.ColorRole.WindowText, QColor("white"))
    palette.setColor(QPalette.ColorRole.Highlight, QColor("yellow"))
    intervals.plot.setPalette(palette)
    assert not intervals.plot.grab().isNull()
    intervals.help_button.setFocus()
    qtbot.keyClick(intervals.help_button, Qt.Key.Key_Space)
    assert intervals.help_text.isVisible()
    assert "Dependence across periods" in intervals.help_text.text()
    panel.consent_checkbox.setChecked(False)
    assert intervals.isHidden() and not intervals.plot.rows


def test_drawdown_period_switch_updates_plot_and_details_without_reads(qtbot, study_db, monkeypatch):
    import fpdb_3_legacy.research_longitudinal_paired as paired

    reads = []
    read = paired.read_series

    def counted(*args):
        reads.append(1)
        return read(*args)

    monkeypatch.setattr(paired, "read_series", counted)
    panel = _panel(study_db, qtbot)
    panel.study_mode.setCurrentIndex(1)
    panel.player_edit.setText("Hero")
    panel.before_editor.set_calendar_dates(date(2026, 3, 1), date(2026, 3, 1))
    panel.after_editor.set_calendar_dates(date(2026, 3, 2), date(2026, 3, 3))
    panel.consent_checkbox.setChecked(True)
    panel.compare_button.click()
    widget = panel.paired_curves.drawdown
    assert widget.plot.trace is widget.traces["A"]
    widget.period.setCurrentText("B")
    assert widget.plot.trace is widget.traces["B"]
    assert "Maximum drawdown" in widget.details.text() and "Peak" in widget.details.text()
    assert not widget.plot.grab().isNull()
    assert len(reads) == 2
    panel.consent_checkbox.setChecked(False)
    assert not widget.traces and widget.plot.trace is None


def test_shared_stake_recomputes_and_restores_all_scope(qtbot, study_db, tmp_path, monkeypatch):
    import fpdb_3_legacy.GuiLongitudinalStudy as gui

    panel = _panel(study_db, qtbot)
    panel.study_mode.setCurrentIndex(1)
    panel.player_edit.setText("Hero")
    panel.before_editor.set_calendar_dates(date(2026, 3, 1), date(2026, 3, 1))
    panel.after_editor.set_calendar_dates(date(2026, 3, 2), date(2026, 3, 5))
    panel.consent_checkbox.setChecked(True)
    panel.compare_button.click()
    assert panel.paired_summary.item(0, 2).text() == "7"
    assert "/7 (" in panel.paired_summary.item(8, 2).text()
    assert panel.paired_summary.item(8, 3).text() == "Unavailable"
    all_ev = panel.paired_summary.item(8, 2).text()
    scope = panel.stake_comparison.scope
    assert scope.count() == 2
    scope.setCurrentIndex(1)
    assert panel.consent_checkbox.isChecked()
    assert panel.paired_summary.item(0, 2).text() == "2"
    assert panel.paired_summary.item(8, 2).text() != all_ev
    assert len(panel.paired_curves.curves.after) == 1
    assert "USD" in panel.paired_periods.text()
    monkeypatch.setattr(gui.QFileDialog, "getExistingDirectory", lambda *args: str(tmp_path))
    panel.paired_export_button.click()
    document = json.loads((tmp_path / "paired.json").read_text())
    assert document["population"]["criteria"]["site_id"] == "[redacted]"
    scope.setCurrentIndex(0)
    assert panel.paired_summary.item(0, 2).text() == "7"
    assert panel.paired_summary.item(8, 2).text() == all_ev
    panel.after_editor.hands_checkbox.setChecked(True)
    assert scope.count() == 0 and not panel.paired_export_button.isEnabled()


# ---------------------------------------------------------------------------
# The panel against the hand-checked corpus.
# ---------------------------------------------------------------------------


def test_compute_renders_the_hand_checked_report(qtbot, study_db: Database) -> None:
    panel = _panel(study_db, qtbot)
    panel.player_edit.setText("Hero")
    _set_window(panel.window_editor, _qdatetime(2026, 3, 1), _qdatetime(2026, 3, 2))

    panel.compute_button.click()

    assert "8 hands in 2 sessions" in panel.status_label.text()
    assert panel.report_values["hands"].text() == "8"
    assert "43.75" in panel.report_values["bb_per_100"].text()
    # Money is stored in minor units and the panel converts before displaying,
    # the Session Viewer's own conversion: 350 minor is $3.50, not $350.
    profit_text = panel.report_values["profit"].text()
    assert format_currency(3.5, "USD", show_plus=True) in profit_text
    assert "350" not in profit_text
    assert format_currency(0.4, "USD") in panel.report_values["rake"].text()
    assert format_currency(2.0, "USD") in panel.report_values["drawdown"].text()
    # The hand-derived day-1 interval from the first tranche, rendered.
    uncertainty = panel.report_values["uncertainty"].text()
    assert "[-50.0, 100.0]" in uncertainty
    assert "unit session" in uncertainty
    assert "2000 replicates" in uncertainty
    assert panel.report_values["rewards"].text() == "Not recorded"
    assert panel.exposure_table.rowCount() == 1
    assert panel.exposure_table.item(0, 1).text() == "8"
    # The stake column is converted too, not left in raw minor units.
    assert format_currency(1.0, "USD") in panel.exposure_table.item(0, 0).text()
    assert panel.exposure_table.horizontalHeaderItem(0).text() == "Big blind"
    assert panel.notes_list.count() > 0
    assert panel.transitions_list.count() == 1  # the "no change" placeholder
    assert len(panel.quotes_chart.candle_geometry()) == 2  # day 1's two sessions


def test_compute_converts_the_transition_stakes_before_displaying(qtbot, study_db: Database) -> None:
    panel = _panel(study_db, qtbot)
    panel.player_edit.setText("Hero")
    _set_window(panel.window_editor, _qdatetime(2026, 3, 2), _qdatetime(2026, 3, 4))

    panel.compute_button.click()

    # The corpus moves Hero from bb 200 to bb 100 (minor units) on March 3.
    assert panel.transitions_list.count() == 1
    text = panel.transitions_list.item(0).text()
    assert "2026-03-03" in text  # date-only, coarsened
    assert "down" in text
    assert format_currency(2.0, "USD") in text
    assert format_currency(1.0, "USD") in text
    assert "200" not in text
    assert "100" not in text


def test_compute_surfaces_a_refusal_in_the_status_line(qtbot, study_db: Database) -> None:
    panel = _panel(study_db, qtbot)
    panel.player_edit.setText("Hero")
    panel.window_editor.calendar_checkbox.setChecked(True)
    panel.window_editor.start_edit.setDateTime(_qdatetime(2026, 3, 3))
    panel.window_editor.end_edit.setDateTime(_qdatetime(2026, 3, 2))

    panel.compute_button.click()

    assert "start < end" in panel.status_label.text()


def test_export_writes_the_versioned_files(qtbot, study_db: Database, tmp_path: Path, monkeypatch) -> None:
    panel = _panel(study_db, qtbot)
    panel.player_edit.setText("Hero")
    _set_window(panel.window_editor, _qdatetime(2026, 3, 1), _qdatetime(2026, 3, 2))
    monkeypatch.setattr(
        "fpdb_3_legacy.GuiLongitudinalStudy.QFileDialog.getExistingDirectory",
        lambda *args, **kwargs: str(tmp_path),
    )

    panel.compute_button.click()
    panel.export_button.click()

    assert "sha256:" in panel.export_status.text()
    document = json.loads((tmp_path / "longitudinal.json").read_text(encoding="utf-8"))
    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert verify_manifest(manifest, document)
    assert document["sample"]["hands"] == 8
    assert document["population"]["criteria"]["player_id"] == "[redacted]"
    assert "Hero" not in json.dumps(document)


def test_paired_compare_plants_the_grant_and_shows_the_refusal(qtbot, study_db: Database) -> None:
    panel = _panel(study_db, qtbot)
    panel.player_edit.setText("Hero")
    _set_window(panel.before_editor, _qdatetime(2026, 3, 1), _qdatetime(2026, 3, 2))
    _set_window(panel.after_editor, _qdatetime(2026, 3, 2), _qdatetime(2026, 3, 4))

    # Unchecked: the module gate refuses, and the panel shows the refusal.
    panel.compare_button.click()
    assert "one identity" in panel.paired_status_label.text()
    assert panel.paired_result_label.text() == "—"

    # Checked: the checkbox only plants the grant; the module computes.
    panel.consent_checkbox.setChecked(True)
    panel.consent_statement.setText("UI test consent")
    panel.compare_button.click()

    assert "-27.0833" in panel.paired_result_label.text()
    assert "session" in panel.paired_result_label.text()
    # The success message must not erase the computed diagnostics: the
    # composition warning stays in the status line and the comparison's own
    # notes stay visible.
    status = panel.paired_status_label.text()
    assert "Computed under recorded consent" in status
    assert "composition changed: True" in status
    assert "hands -2" in status
    notes = [panel.paired_notes_list.item(row).text() for row in range(panel.paired_notes_list.count())]
    assert any("Unequal volume" in note for note in notes)
    assert any("composition" in note for note in notes)

    # A later refusal must not leave a stale delta or stale notes on screen.
    panel.consent_checkbox.setChecked(False)
    assert panel.paired_result_label.text() == "—"
    assert panel.paired_notes_list.count() == 0
    assert panel.export_button.isEnabled() is False
    panel.compare_button.click()
    assert panel.paired_result_label.text() == "—"
    assert panel.paired_notes_list.count() == 0
    assert "PairedConsent" in panel.paired_status_label.text()


def _compute_first_day(panel):
    panel.player_edit.setText("Hero")
    _set_window(panel.window_editor, _qdatetime(2026, 3, 1), _qdatetime(2026, 3, 2))
    panel.compute_button.click()
    assert panel.export_button.isEnabled()


def _assert_window_cleared(panel):
    assert all(value.text() == "—" for value in panel.report_values.values())
    assert panel.exposure_table.rowCount() == 0
    assert panel.notes_list.count() == panel.transitions_list.count() == 0
    assert not panel.quotes_chart.candle_geometry()
    assert not panel.quotes_summary.text()
    assert not panel.export_button.isEnabled()


def test_edits_cancel_failure_empty_and_recovery(qtbot, study_db, monkeypatch):
    panel = _panel(study_db, qtbot)
    _compute_first_day(panel)
    panel.window_editor.end_edit.setDateTime(_qdatetime(2026, 2, 28))
    _assert_window_cleared(panel)
    panel.compute_button.click()
    assert "start < end" in panel.status_label.text()
    _assert_window_cleared(panel)
    panel.cancel_button.click()
    assert panel.report_values["hands"].text() == "8"
    assert panel.export_button.isEnabled()

    import fpdb_3_legacy.GuiLongitudinalStudy as gui

    read = gui.read_series
    monkeypatch.setattr(gui, "read_series", lambda *a: (_ for _ in ()).throw(RuntimeError("read failed")))
    panel.compute_button.click()
    assert "read failed" in panel.status_label.text()
    _assert_window_cleared(panel)
    monkeypatch.setattr(gui, "read_series", read)
    panel.player_edit.setText("Nobody")
    panel.compute_button.click()
    assert "No hands" in panel.status_label.text()
    _assert_window_cleared(panel)
    panel.player_edit.setText("Hero")
    panel.compute_button.click()
    assert panel.export_button.isEnabled()


def test_export_requires_current_result_even_after_directory_dialog(qtbot, study_db, tmp_path, monkeypatch):
    import fpdb_3_legacy.GuiLongitudinalStudy as gui

    panel = _panel(study_db, qtbot)
    writes = []
    monkeypatch.setattr(gui, "export_longitudinal_study", lambda *a: writes.append(a))
    panel._export_study()
    assert not writes
    _compute_first_day(panel)

    def change_selection(*args):
        panel.window_editor.hands_checkbox.setChecked(True)
        return str(tmp_path)

    monkeypatch.setattr(gui.QFileDialog, "getExistingDirectory", change_selection)
    panel.export_button.click()
    assert not writes
    _assert_window_cleared(panel)


def test_paired_edits_and_withdrawal_leave_independent_window_available(qtbot, study_db):
    panel = _panel(study_db, qtbot)
    _compute_first_day(panel)
    _set_window(panel.before_editor, _qdatetime(2026, 3, 1), _qdatetime(2026, 3, 2))
    _set_window(panel.after_editor, _qdatetime(2026, 3, 2), _qdatetime(2026, 3, 4))
    panel.consent_checkbox.setChecked(True)
    panel.compare_button.click()
    assert "Delta" in panel.paired_result_label.text()
    panel.after_editor.hands_checkbox.setChecked(True)
    panel.after_editor.hands_spin.setValue(2)
    assert panel.paired_result_label.text() == "—"
    assert panel.cancel_paired_button.isEnabled()
    panel.cancel_paired_button.click()
    assert not panel.after_editor.hands_checkbox.isChecked()
    assert not panel.consent_checkbox.isChecked()
    panel.consent_checkbox.setChecked(True)
    panel.compare_button.click()
    assert "Delta" in panel.paired_result_label.text()
    panel.consent_checkbox.setChecked(False)
    assert panel.paired_result_label.text() == "—"
    assert panel.paired_notes_list.count() == 0
    assert panel.export_button.isEnabled()
    assert panel.report_values["hands"].text() == "8"
    panel.window_editor.hands_checkbox.setChecked(True)
    panel.window_editor.hands_spin.setValue(2)
    _assert_window_cleared(panel)


def test_cancel_paired_selection_restores_player_without_regranting_consent(qtbot, study_db):
    panel = _panel(study_db, qtbot)
    panel.player_edit.setText("Hero")
    _set_window(panel.before_editor, _qdatetime(2026, 3, 1), _qdatetime(2026, 3, 2))
    _set_window(panel.after_editor, _qdatetime(2026, 3, 2), _qdatetime(2026, 3, 4))
    panel.consent_checkbox.setChecked(True)
    panel.compare_button.click()
    assert "Delta" in panel.paired_result_label.text()

    panel.player_edit.setText("Nobody")
    panel.consent_checkbox.setChecked(False)
    assert panel.paired_result_label.text() == "—"
    assert panel.cancel_paired_button.isEnabled()
    panel.cancel_paired_button.click()
    assert panel.player_edit.text() == "Hero"
    assert not panel.consent_checkbox.isChecked()
    assert panel.paired_result_label.text() == "—"
    panel.compare_button.click()
    assert "PairedConsent" in panel.paired_status_label.text()


def test_late_compute_cannot_replace_newer_result_or_repaint_closed_panel(qtbot, study_db, monkeypatch):
    import fpdb_3_legacy.GuiLongitudinalStudy as gui

    panel = _panel(study_db, qtbot)
    _compute_first_day(panel)
    read = gui.read_series

    def replace_during_read(*args):
        rows = read(*args)
        monkeypatch.setattr(gui, "read_series", read)
        panel.player_edit.setText("Nobody")
        panel.compute_button.click()
        return rows

    monkeypatch.setattr(gui, "read_series", replace_during_read)
    panel.compute_button.click()
    _assert_window_cleared(panel)
    assert "No hands" in panel.status_label.text()
    panel.player_edit.setText("Hero")

    def close_during_read(*args):
        rows = read(*args)
        panel.close_owned_database()
        return rows

    monkeypatch.setattr(gui, "read_series", close_during_read)
    panel.compute_button.click()
    _assert_window_cleared(panel)


def test_late_paired_comparison_cannot_restore_withdrawn_consent(qtbot, study_db, monkeypatch):
    import fpdb_3_legacy.GuiLongitudinalStudy as gui

    panel = _panel(study_db, qtbot)
    panel.player_edit.setText("Hero")
    _set_window(panel.before_editor, _qdatetime(2026, 3, 1), _qdatetime(2026, 3, 2))
    _set_window(panel.after_editor, _qdatetime(2026, 3, 2), _qdatetime(2026, 3, 4))
    panel.consent_checkbox.setChecked(True)
    compare = gui.compare_paired_with_series
    completed = []

    def withdraw_during_comparison(*args, **kwargs):
        result = compare(*args, **kwargs)
        completed.append(True)
        panel.consent_checkbox.setChecked(False)
        return result

    monkeypatch.setattr(gui, "compare_paired_with_series", withdraw_during_comparison)
    panel.compare_button.click()
    assert completed == [True]
    assert panel.paired_result_label.text() == "—"
    assert panel.paired_notes_list.count() == 0


def test_paired_compare_surfaces_the_identity_refusal(qtbot, study_db: Database) -> None:
    # Empty player filter: a before window of Villain's hands (March 1,
    # 10:30-10:40) against the following days (Hero's) -- the union check
    # refuses, and the panel shows it.
    panel = _panel(study_db, qtbot)
    _set_window(panel.before_editor, _qdatetime(2026, 3, 1, 10, 30), _qdatetime(2026, 3, 1, 10, 40))
    _set_window(panel.after_editor, _qdatetime(2026, 3, 2), _qdatetime(2026, 3, 4))
    panel.consent_checkbox.setChecked(True)

    panel.compare_button.click()

    assert "one identity" in panel.paired_status_label.text()
    assert panel.paired_result_label.text() == "—"
