"""The report's actions are separated: one loads, one saves what is shown (#1088).

Export used to sit under the filters, beside Refresh, painted the same accent -- two primary
buttons, one of which does not run the report. It lives in the report's toolbar now, above the
results it saves. What this file holds in place is that move and the semantics the issue asks
for, which are easy to lose in a refactor:

* Export is in the toolbar, keeps its callback, and does not apply the draft: it saves the
  graph on screen, and an edit the reader has not applied is not part of it;
* Refresh still runs the query exactly once per click;
* Reset stages its edits -- it rewrites the criteria and loads nothing;
* a change of density or theme is a visual change and runs no query at all.
"""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QToolButton

from fpdb_3_legacy.Filters import _accepted_positional_count
from tools import report_screens as screens
from tools.report_corpus import build_corpus

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]

BASE = (1280, 800)


@pytest.fixture(scope="module")
def corpus(tmp_path_factory: pytest.TempPathFactory):
    return build_corpus(tmp_path_factory.mktemp("report-actions"))


@pytest.fixture
def graph(corpus):
    built = screens.assemble("graph viewer", corpus)
    built.show(*BASE)
    screens.settle()
    try:
        yield built
    finally:
        screens.close(built)


def _apply(filters):
    """The button the report told the sidebar to use for its query."""
    return getattr(filters, f"Button{filters.apply_button}")


def test_export_is_in_the_report_toolbar_and_not_under_the_filters(graph) -> None:
    """One action loads the report; the export works on what the results show."""
    filters = graph.page.filters
    export = graph.page.export_button

    assert graph.chips_bar.isAncestorOf(export), "Export is not in the bar above the results"
    assert filters._footer is not None and not filters._footer.isAncestorOf(export)
    assert not hasattr(filters, "Button2"), "the sidebar still builds a second action of its own"
    assert [child.text() for child in filters._footer.findChildren(type(filters.reset_button))] == [
        _apply(filters).text(),
        filters.reset_button.text(),
    ], "the sidebar offers more than the action that loads the report and Reset"
    assert export.toolTip()


def test_export_saves_the_graph_on_screen_and_leaves_the_draft_alone(graph, tmp_path, monkeypatch) -> None:
    """Export keeps its callback: the picture is the one drawn, not the one the draft asks for."""
    filters = graph.page.filters
    plotted = graph.page.plot_widget
    assert plotted is not None, "the fixture drew no graph, so this would export nothing"

    # An edit the reader has not applied: one game switched off in the draft.
    filters.cbGames["omahahi"].setChecked(False)
    screens.settle()
    assert filters.has_pending_changes(), "the edit did not register as pending"

    selected: list[str] = []
    messages: list[tuple[str, str]] = []
    stored_settings: dict[str, str] = {}

    class Settings:
        def __init__(self, organization: str, application: str):
            assert (organization, application) == ("FPDB", "FPDB 3")

        def value(self, key: str, default: str, **kwargs) -> str:
            assert kwargs == {"type": str}
            return stored_settings.get(key, default)

        def _set_value(self, key: str, value: str) -> None:
            stored_settings[key] = value

        def __getattr__(self, name: str):
            if name == "setValue":
                return self._set_value
            raise AttributeError(name)

    def choose_path(_parent, _title, suggested, _filter):
        selected.append(suggested)
        return str(tmp_path / "chosen-graph.png"), "PNG images (*.png)"

    monkeypatch.setattr("fpdb_3_legacy.GuiGraphViewer.QFileDialog.getSaveFileName", choose_path)
    monkeypatch.setattr("fpdb_3_legacy.GuiGraphViewer.QSettings", Settings)
    monkeypatch.setattr(
        "fpdb_3_legacy.GuiGraphViewer.QMessageBox.information",
        lambda _parent, title, text: messages.append((title, text)),
    )
    graph.page.export_button.click()
    screens.settle()

    written = tmp_path / "chosen-graph.png"
    assert written.exists() and written.stat().st_size > 1000, "Export wrote no picture"
    assert selected and "fpdb-graph-" in selected[0] and selected[0].endswith(".png")
    assert stored_settings["graphViewer/lastExportDirectory"] == str(tmp_path)
    assert messages and str(written) in messages[0][1]
    assert graph.page.plot_widget is plotted, "Export redrew the graph instead of saving the one on screen"
    assert filters.has_pending_changes(), "Export applied the draft"
    assert graph.chips_bar.pending, "the bar no longer reports the edit as unapplied"

    monkeypatch.setattr(
        "fpdb_3_legacy.GuiGraphViewer.QFileDialog.getSaveFileName",
        lambda _parent, _title, suggested, _filter: (
            selected.append(suggested) or (str(tmp_path / "second-graph.png"), "PNG images (*.png)")
        ),
    )
    graph.page.exportGraph()
    assert selected[1].startswith(str(tmp_path)), "the next export forgot the chosen folder"


def test_export_cancel_does_not_write_a_file(graph, monkeypatch) -> None:
    grabs: list[bool] = []

    def record_grab() -> None:
        grabs.append(True)

    monkeypatch.setattr("fpdb_3_legacy.GuiGraphViewer.QFileDialog.getSaveFileName", lambda *_: ("", ""))
    monkeypatch.setattr(graph.page.plot_widget, "grab", record_grab)
    monkeypatch.setattr(
        "fpdb_3_legacy.GuiGraphViewer.QMessageBox.information",
        lambda *_: pytest.fail("cancelled export reported success"),
    )

    graph.page.exportGraph()

    assert not grabs, "cancelled export captured or saved the plot"


def test_export_reports_a_failed_image_save(graph, monkeypatch) -> None:
    class FailedPixmap:
        def save(self, *_args):
            return False

    warnings: list[tuple[str, str]] = []
    monkeypatch.setattr(
        "fpdb_3_legacy.GuiGraphViewer.QFileDialog.getSaveFileName",
        lambda *_: ("/chosen/graph.png", "PNG images (*.png)"),
    )
    monkeypatch.setattr(graph.page.plot_widget, "grab", FailedPixmap)
    monkeypatch.setattr(
        "fpdb_3_legacy.GuiGraphViewer.QMessageBox.warning",
        lambda _parent, title, text: warnings.append((title, text)),
    )
    monkeypatch.setattr(
        "fpdb_3_legacy.GuiGraphViewer.QMessageBox.information",
        lambda *_: pytest.fail("failed export reported success"),
    )

    graph.page.exportGraph()

    assert warnings and warnings[0][1]


def test_refresh_runs_the_query_once_per_click(graph) -> None:
    """A clicked button is one load: one generation and one run of the report's load, per click.

    The generation alone would not notice a wrapper that ran the callback twice: the second
    run reads the same generation, so only the report's own load tells the two apart.
    """
    filters = graph.page.filters
    before = filters.last_request
    assert before is not None, "the fixture loaded nothing, so a generation would mean nothing"

    loads: list[bool] = []
    report_load = filters.callback["button1"]
    wanted = _accepted_positional_count(report_load)

    def counted(checked: bool = False):
        loads.append(checked)
        return report_load(*(checked,)[:wanted])

    filters.Button1.clicked.disconnect()  # this test connects the loader exactly once
    filters.registerButton1Callback(counted)

    _apply(filters).click()
    screens.settle()

    after = filters.last_request
    assert after is not None and after.generation == before.generation + 1, (
        f"one click moved the generation from {before.generation} to {after.generation}"
    )
    assert len(loads) == 1, f"one click ran the report's load {len(loads)} times"


def test_reset_stages_its_edits_instead_of_loading(graph) -> None:
    """Reset rewrites the criteria and runs nothing until the reader asks for a load."""
    filters = graph.page.filters
    filters.cbGames["omahahi"].setChecked(False)
    screens.settle()
    assert filters.has_pending_changes()

    camera = filters.last_request
    filters.reset_button.click()
    screens.settle()

    assert filters.last_request is camera, "Reset loaded the report"
    assert all(box.isChecked() for box in filters.cbGames.values()), "Reset left a criterion off its default"


def test_a_density_or_theme_change_runs_no_query(graph) -> None:
    """Restyling is a visual change: no load, no new request, no chips rewritten.

    The whole body, the restore included, runs inside ``application_state()``: a theme
    switch writes the application's stylesheet and palette, and its padding grows the
    minimum size of every window a later test measures -- a 1024px laptop window stopped
    fitting once a test restored a theme and left it installed (#1086).
    """
    from fpdb_3_legacy.ThemeManager import ThemeManager
    from tests.helpers.qt_application_state import application_state

    filters = graph.page.filters
    manager = ThemeManager()
    density = manager.get_filter_density()
    theme = manager.get_qt_material_theme()
    camera = filters.last_request
    chips = graph.chips_bar.chips
    with application_state():
        try:
            manager.set_filter_density("comfortable", save=False)
            filters.apply_density()
            manager.set_qt_material_theme("light_teal.xml", save=False)
            ThemeManager().apply_legacy_polish()
            screens.settle()
            assert filters.last_request is camera, "a visual change started a load"
            assert graph.chips_bar.chips == chips, "a visual change rewrote the applied filters"
            assert _apply(filters).isEnabled()
        finally:
            manager.set_filter_density(density, save=False)
            manager.set_qt_material_theme(theme, save=False)


def test_the_export_button_survives_a_rebuild_without_duplicating(graph) -> None:
    """A chip change rebuilds the bar's row: Export stays one button, still the report's.

    The actions are held by the bar rather than rebuilt with the chips, so a rebuild that
    forgot them would empty the toolbar, and one that re-added them from the filters would
    leave two Export buttons -- either way the reader gets a different picture.
    """
    chips_bar = graph.chips_bar

    def actions():
        return [child for child in chips_bar.findChildren(QToolButton) if child.objectName() == "filterBarAction"]

    assert actions() == [graph.page.export_button], "the bar does not hold exactly the report's action"

    graph.page.filters.cbGames["omahahi"].setChecked(False)  # a chip change, so a rebuild
    screens.settle()

    assert actions() == [graph.page.export_button], "the rebuild duplicated or dropped the report's action"
