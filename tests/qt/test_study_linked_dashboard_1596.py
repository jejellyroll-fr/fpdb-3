"""Exercise linked sizing filters in the actual Study dashboard."""

import os
from pathlib import Path
from time import perf_counter

import pytest
from PySide6.QtCore import Qt

from fpdb_3_legacy.analytics_query import run_hand_ids, run_query
from fpdb_3_legacy.GuiStudyDashboard import GuiStudyDashboard
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.research_studies import builtin_studies
from fpdb_3_legacy.research_study_dashboard import COMPARISON_HERO_VS_FIELD, StudyDashboardModel
from fpdb_3_legacy.research_study_explorer import StudyExplorerModel
from tests.test_study_linked_populations_1596 import opening_hand

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


def import_synthetic_hands(tmp_path, importer, plo):
    source = tmp_path / "synthetic.txt"
    source.write_text("\n".join((opening_hand(991001, plo, True, 0.20),
                                 opening_hand(991002, plo, False, 0.30))), encoding="utf-8")
    assert importer.addImportFile(
        str(source), source_declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)
    )
    assert importer.runImport()[0] == 2


@pytest.mark.parametrize("plo,study,size", [
    (False, "preflop_rfi", (1100, 760)),
    (True, "plo_preflop_rfi", (640, 700)),
])
def test_linked_dashboard_refresh_and_keyboard(qtbot, tmp_path, importer, fresh_db, plo, study, size):
    import_synthetic_hands(tmp_path, importer, plo)
    explorer = StudyExplorerModel(builtin_studies(), tmp_path / "history.json")
    model = StudyDashboardModel(explorer.open_study(study, remember=False), min_sample=0)
    model.set_comparison(COMPARISON_HERO_VS_FIELD)
    model.set_active_panel("sizing")
    started = perf_counter()
    dashboard = GuiStudyDashboard(db=fresh_db, model=model)
    qtbot.addWidget(dashboard)
    dashboard.resize(*size)
    dashboard.show()
    capture = os.environ.get("FPDB_STUDY_CAPTURE_DIR")

    def wait_and_capture(stage, started):
        fingerprint = model.fingerprint("sizing")
        qtbot.waitUntil(lambda: fingerprint in dashboard._results, timeout=15000)
        elapsed_ms = (perf_counter() - started) * 1000
        qtbot.wait(50)
        if capture:
            target = Path(capture)
            target.mkdir(parents=True, exist_ok=True)
            name = f"{study}-{stage}"
            assert dashboard.grab().save(str(target / f"{name}.png"))
            (target / f"{name}.txt").write_text(
                f"size={dashboard.width()}x{dashboard.height()} refresh_ms={elapsed_ms:.1f}\n"
                f"{dashboard.sample_label.text()}\n", encoding="utf-8"
            )

    try:
        wait_and_capture("initial", started)
        started = perf_counter()
        dashboard.add_cross_filter("sizing_bucket", "125-150", "Selected size")
        wait_and_capture("filtered", started)
        assert model.panel_query("sizing").filters["sizing_bucket"] == "125-150"
        drill = model.drill_context("sizing")
        assert len(run_hand_ids(fresh_db, drill.side_query("hero"))) == 1
        assert run_hand_ids(fresh_db, drill.side_query("field")) == []
        assert run_query(fresh_db, model.side_query("sizing", True)).total_opportunities == 1
        started = perf_counter()
        dashboard.remove_cross_filter("sizing_bucket")
        wait_and_capture("reset", started)
        assert "sizing_bucket" not in model.panel_query("sizing").filters
        chart = dashboard._distribution_widgets["sizing"]

        def ticks():
            return chart.plot.getAxis("bottom")._tickLevels[0]

        dashboard.resize(640, 700)
        qtbot.waitUntil(lambda: len(ticks()) < len(chart._bins), timeout=3000)
        assert ticks()[0][0] == 0 and ticks()[-1][0] == len(chart._bins) - 1
        dashboard.resize(1100, 760)
        qtbot.waitUntil(lambda: len(ticks()) == len(chart._bins), timeout=3000)
        dashboard.panel_list.setFocus()
        qtbot.keyClick(dashboard.panel_list, Qt.Key.Key_Up)
        assert model.state.active_panel != "sizing"
    finally:
        dashboard.shutdown_workers()
