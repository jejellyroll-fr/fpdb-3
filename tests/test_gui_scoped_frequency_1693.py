"""The comparison view keeps unmatched rows and emits exact local identities."""

from decimal import Decimal as D

import pytest
from PySide6.QtWidgets import QApplication

from fpdb_3_legacy.gui_scoped_frequency import GuiScopedFrequency
from fpdb_3_legacy.research_matched_frequency import ObservedDecision, compare_matched_frequency
from fpdb_3_legacy.research_preflop_opportunities import BU_UNOPENED
from fpdb_3_legacy.research_scoped_frequency import ComparisonScope, ScopedFrequency
from tests.test_matched_frequency_1693 import FOLD, RAISE, context, reference

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


def test_view_preserves_unmatched_and_replay_identity():
    app = QApplication.instance() or QApplication([])
    observed = [ObservedDecision(context(i), action) for i, action in enumerate((RAISE, RAISE, FOLD))]
    comparison = compare_matched_frequency(observed, [reference(0, "0.2"), reference(1, "0.8")],
                                           manifest_digest="manifest", generation="generation", target="Raise")
    result = ScopedFrequency(ComparisonScope(BU_UNOPENED, {}), "Raise", comparison, None, "original")
    dialog = GuiScopedFrequency(result)
    emitted = []
    dialog.replay_requested.connect(emitted.append)
    assert dialog.table.rowCount() == 3
    assert "+50.0 percentage points" in dialog.summary.text()
    assert "Field: unavailable" in dialog.summary.text()
    dialog._replay(2, 0)
    assert emitted == [observed[2].context]
    dialog.reject()
    assert dialog.frequency.return_context == "original"
    dialog.deleteLater()
    app.processEvents()


def test_no_matches_does_not_show_a_strategy_delta():
    app = QApplication.instance() or QApplication([])
    observed = [ObservedDecision(context(0), FOLD)]
    comparison = compare_matched_frequency(observed, [], manifest_digest="manifest",
                                           generation="generation", target="Raise")
    dialog = GuiScopedFrequency(ScopedFrequency(ComparisonScope(BU_UNOPENED, {}), "Raise", comparison, None, None))
    assert "Matched difference: Unavailable" in dialog.summary.text()
    assert comparison.expected_count == D(0)
    dialog.deleteLater()
    app.processEvents()
