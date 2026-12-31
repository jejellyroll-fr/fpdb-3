"""Screen-sharing mode masks identifiers and blocks external navigation."""

import pytest

from fpdb_3_legacy.chip_flows import FlowUnit, HandLedger, SeatLedger, aggregate_flows
from fpdb_3_legacy.GuiChipFlows import GuiChipFlows

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


def test_privacy_masks_visible_data_and_keeps_financial_selection(qtbot, monkeypatch):
    unit = FlowUnit("tournament", "chips", 987654)
    report = aggregate_flows([HandLedger(85126, unit, (SeatLedger(776655, 1, 100, 0),
                                                       SeatLedger(2, 2, 100, 195)), 200, 5)])
    window = GuiChipFlows(None, None, None, db=object())
    qtbot.addWidget(window)
    window.loaded(report, {776655: "SENTINEL_NAME", 2: "SENTINEL_NAME"},
                  ({85126: "2026-12-31 13:15:00"}, {85126: "Ah Kh"}))
    key = window.selection
    window.privacy.setChecked(True)
    assert window.selection == key
    text = " ".join([window.unit.currentText(), window.group_status.text(), window.inspector_status.text(),
                     window.hands.item(0).text(), window.sankey.accessibleDescription()] +
                    [window.table.item(r, c).text() for r in range(window.table.rowCount())
                     for c in range(window.table.columnCount())])
    for secret in ("SENTINEL_NAME", "987654", "85126", "776655", "2026-12-31", "Ah Kh"):
        assert secret not in text
    assert not window.replay_button.isEnabled() and not window.viewer_button.isEnabled()
    monkeypatch.setattr(window, "open_hand", lambda _hand: pytest.fail("unmasked replay"))
    window._replay_selected()
    window.failed("/private/SENTINEL_NAME")
    assert "SENTINEL_NAME" not in window.status.text()
    window.privacy.setChecked(False)
    assert window.selection == key


def test_diagram_and_table_visible_after_compact_resize(qtbot):
    window = GuiChipFlows(None, None, None, db=object())
    qtbot.addWidget(window)
    window.resize(640, 580)
    window.show()
    qtbot.wait(20)
    assert window.width() == 640 and window.height() == 580
    window.resize(1366, 768)
    qtbot.wait(20)
    assert window.views.isVisible()
    assert window.table.isVisible()


def test_aliases_remain_distinct_with_existing_french_catalog(monkeypatch):
    import builtins

    from fpdb_3_legacy.chip_flow_privacy import ReviewAliases

    translations = {"Player {number}": "Nom du joueur", "Hand {number}": "Numéro de la main",
                    "Event {number}": "Numéro de street", "Player": "Joueur",
                    "Hand": "Main", "Tournament": "Tournoi"}
    monkeypatch.setattr(builtins, "_", lambda value: translations.get(value, value), raising=False)
    aliases = ReviewAliases()
    report = aggregate_flows([
        HandLedger(1, FlowUnit("tournament", "chips", 10), (SeatLedger(1, 1, 100, 0), SeatLedger(2, 2, 100, 200)), 200, 0),
        HandLedger(2, FlowUnit("tournament", "chips", 20), (SeatLedger(1, 1, 100, 0), SeatLedger(2, 2, 100, 200)), 200, 0),
    ])
    aliases.reset(report, {1: "A", 2: "B"})
    assert aliases.player(1) != aliases.player(2)
    assert aliases.hand(1) != aliases.hand(2)
    assert aliases.event(10) != aliases.event(20)


def test_aliases_remain_stable_across_samples():
    from fpdb_3_legacy.chip_flow_privacy import ReviewAliases

    unit = FlowUnit("tournament", "chips", 20)
    first = aggregate_flows([HandLedger(20, unit, (SeatLedger(20, 1, 100, 0),
                                                    SeatLedger(30, 2, 100, 200)), 200, 0)])
    second = aggregate_flows([HandLedger(10, FlowUnit("tournament", "chips", 10),
                                         (SeatLedger(10, 1, 100, 0), SeatLedger(20, 2, 100, 200)), 200, 0)])
    aliases = ReviewAliases()
    aliases.reset(first, {20: "A", 30: "B"})
    labels = aliases.player(20), aliases.hand(20), aliases.event(20)
    aliases.reset(second, {10: "C", 20: "A"})
    assert labels == (aliases.player(20), aliases.hand(20), aliases.event(20))
    assert aliases.player(10) != aliases.player(20)


def test_privacy_hides_open_replays_even_when_close_refused(qtbot):
    class RefusingReplay:
        hidden = False

        def hide(self):
            self.hidden = True

        def close(self):
            return False

    window = GuiChipFlows(None, None, None, db=object())
    qtbot.addWidget(window)
    replay = RefusingReplay()
    window._replayers.append(replay)
    window.privacy.setChecked(True)
    assert replay.hidden and replay in window._replayers


def test_privacy_closes_open_study_comparison(qtbot):
    from fpdb_3_legacy.chip_flow_study import StudyCohort, compare_periods

    unit = FlowUnit("cash", "EUR")
    report = aggregate_flows([HandLedger(85126, unit, (SeatLedger(1, 1, 100, 0),
                                                      SeatLedger(2, 2, 100, 195)), 200, 5)])
    cohort = StudyCohort((85126,), unit, 1, {}, 10)
    window = GuiChipFlows(None, None, None, db=object())
    qtbot.addWidget(window)
    window._study = (cohort, cohort)
    window._comparison = compare_periods(cohort, report, cohort, report)
    window._compare_periods()
    dialog = window._comparison_dialog
    assert dialog.isVisible() and not dialog.isModal()
    window.privacy.setChecked(True)
    assert not dialog.isVisible()


def test_privacy_clears_stale_unit_and_reuses_comparison(qtbot):
    from fpdb_3_legacy.chip_flow_study import StudyCohort, compare_periods

    unit = FlowUnit("tournament", "chips", 987654)
    report = aggregate_flows([HandLedger(85126, unit, (SeatLedger(1, 1, 100, 0),
                                                      SeatLedger(2, 2, 100, 195)), 200, 5)])
    window = GuiChipFlows(None, None, None, db=object())
    qtbot.addWidget(window)
    window.loaded(report, {1: "A", 2: "B"})
    cohort = StudyCohort((85126,), unit, 1, {}, 10)
    window._study = (cohort, cohort)
    window._comparison = compare_periods(cohort, report, cohort, report)
    window._compare_periods()
    dialog = window._comparison_dialog
    window._compare_periods()
    assert window._comparison_dialog is dialog
    window.report = None
    window.privacy.setChecked(True)
    assert window.unit.count() == 0 and not dialog.isVisible()


def test_selection_without_diagram_edges_is_safe(qtbot):
    unit = FlowUnit("cash", "EUR")
    report = aggregate_flows([HandLedger(85126, unit, (SeatLedger(1, 1, 100, 0),
                                                      SeatLedger(2, 2, 100, 195)), 200, 5)])
    window = GuiChipFlows(None, None, None, db=object())
    qtbot.addWidget(window)
    window.loaded(report, {1: "A", 2: "B"})
    window.bb.setChecked(True)
    assert not window.sankey.keys
    assert window.sankey.accessibleDescription() == ""
