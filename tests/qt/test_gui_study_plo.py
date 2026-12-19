"""Offscreen UI checks for the shipped PLO study pack (#368)."""

from __future__ import annotations

import pytest
from PySide6.QtCore import Qt

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.GuiStudyDashboard import GuiStudyDashboard
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.research_studies import builtin_studies, panel_unavailable_reason
from fpdb_3_legacy.research_study_explorer import StudyExplorerModel
from tests.helpers import plo_golden as plo

pytestmark = pytest.mark.qt

_STATE: list[object] = []


@pytest.fixture(scope="module")
def plo_db(tmp_path_factory) -> Database:
    directory = tmp_path_factory.mktemp("plo-dashboard-gui")
    config = plo.build_config(directory)
    db = Database(config)
    db.recreate_tables()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = db
    for path in [*plo.plo_files(), *plo.five_card_files(directory / "five-card")]:
        importer.addImportFile(str(path), "PokerStars")
    importer.runImport()
    _STATE.append(importer)
    return db


def test_a_plo_dashboard_runs_on_omaha_and_never_offers_a_holdem_panel(qtbot, plo_db: Database, tmp_path) -> None:
    """A PLO study has no 13x13 grid, but does have known-card hand strength (#1059)."""
    explorer = StudyExplorerModel(builtin_studies(), tmp_path / "history.json")
    selection = explorer.open_study("plo_srp_pfr_ip_flop", remember=False)
    dashboard = GuiStudyDashboard(db=plo_db, selection=selection)
    qtbot.addWidget(dashboard)
    assert "PLO 4c + 5c" in dashboard.context_label.text()
    # A fifteen-hand corpus is under any honest minimum, so ask for every row
    # rather than assert on an empty low-sample screen.
    dashboard.model.set_min_sample(0)
    dashboard.refresh()

    kinds = {panel.kind for panel in dashboard.model.study.panels}
    assert "range_grid" not in kinds
    assert "hand_strength" in kinds
    assert all(
        dashboard.panel_list.item(index).flags() & Qt.ItemFlag.ItemIsEnabled
        for index in range(dashboard.panel_list.count())
    )
    qtbot.waitUntil(lambda: "Hero:" in dashboard.sample_label.text(), timeout=15000)

    # SPR is the axis a four-card game turns on, so it is a panel of its own
    # here rather than an advanced filter.
    dashboard.model.set_active_panel("spr")
    dashboard._load_active_panel()
    qtbot.waitUntil(lambda: dashboard._pages["spr"][1].rowCount() > 0, timeout=15000)

    dashboard.model.set_active_panel("strength")
    dashboard._load_active_panel()
    qtbot.waitUntil(lambda: dashboard._pages["strength"][1].rowCount() > 0, timeout=15000)
    chart = dashboard._hand_strength_widgets["strength"]
    assert "category shares use those" in chart.coverage_label.text()
    assert chart.plot.listDataItems()
    status = dashboard._pages["strength"][0].text()
    assert "without hand state" in status
    assert "unknown)" not in status
    assert "Bars use classified decisions only" in status
    assert "omahahi hands only" in status
    assert "category shares use" in status
    dashboard.close()


def test_a_holdem_study_opened_on_omaha_explains_its_disabled_panels() -> None:
    """The panels that cannot be right for four cards say so, and stay off (#368)."""
    study = builtin_studies().get("srp_pfr_ip_flop")

    for panel in study.panels:
        reason = panel_unavailable_reason(panel, plo.PLO_GAME)
        if panel.kind == "range_grid":
            assert reason and "two hole cards" in reason
        elif panel.kind == "hand_strength":
            # Four-card Omaha high is classified under its own rules (#1059);
            # five-card Omaha is not, and still says why.
            assert reason is None
            wider = panel_unavailable_reason(panel, "5_omahahi")
            assert wider and "classifier" in wider
        else:
            assert reason is None, panel.id


def test_a_river_study_shows_what_its_population_is_before_its_rates(qtbot, tmp_path) -> None:
    """The evidence block is rendered, not only computed (#1060 review).

    Opening the study has to say how many decisions, hands, players and sessions
    the answer rests on, which window it actually covers, and what conditions
    it -- because the panels below are rates over that population and nothing
    else. A dashboard that only ever called the panel would show the rates and
    hide the sentence that makes them readable.
    """
    from tests.helpers import plo_river_golden as river

    directory = tmp_path / "river-evidence"
    directory.mkdir()
    config = river.build_config(directory)
    database = Database(config)
    database.recreate_tables()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = database
    for path in river.river_files():
        importer.addImportFile(str(path), "PokerStars")
    importer.runImport()
    _STATE.append(importer)

    explorer = StudyExplorerModel(builtin_studies(), tmp_path / "history.json")
    selection = explorer.open_study("plo_river_srp_bb_facing_barrel", remember=False)
    dashboard = GuiStudyDashboard(db=database, selection=selection)
    qtbot.addWidget(dashboard)
    dashboard.model.set_min_sample(0)
    dashboard.refresh()
    qtbot.waitUntil(lambda: bool(dashboard.evidence_label.text()), timeout=15000)

    # ``isVisible`` is false while the window itself is not shown, so the check
    # is that the block is no longer hidden and has something to say.
    assert not dashboard.evidence_label.isHidden()
    text = dashboard.evidence_label.text()
    assert "decisions" in text
    assert "players" in text
    assert "window:" in text
    assert "fold:" in text
    dashboard.close()
