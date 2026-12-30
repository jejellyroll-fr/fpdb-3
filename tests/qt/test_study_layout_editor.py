"""Keyboard and recovery paths in the saved-layout editor."""

from dataclasses import replace

import pytest
from PySide6.QtCore import Qt

from fpdb_3_legacy.GuiStudyLayouts import StudyLayoutEditor, StudyLayoutLibrary, default_layout
from fpdb_3_legacy.research_studies import builtin_studies
from fpdb_3_legacy.research_study_layouts import StudyLayoutStore

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


def test_editor_reorders_and_resets_without_changing_catalogue(qtbot):
    registry = builtin_studies()
    initial = default_layout(registry, "srp_pfr_ip_flop", "My layout")
    editor = StudyLayoutEditor(initial, registry)
    qtbot.addWidget(editor)
    editor.panels.setCurrentRow(1)
    editor.move_panel(-1)
    editor.chart.setCurrentIndex(editor.chart.findData("table"))
    editor.minimum.setValue(30)
    editor.accept_layout()
    assert editor.result_layout is not None
    assert editor.result_layout.panels[0].id == initial.panels[1].id
    assert editor.result_layout.panels[0].chart == "table"
    assert editor.result_layout.min_sample == 30
    assert registry.get(initial.study_id).panels[0].id == initial.panels[0].id

    reset = StudyLayoutEditor(editor.result_layout, registry)
    qtbot.addWidget(reset)
    reset.reset_defaults()
    reset.accept_layout()
    assert reset.result_layout == initial


def test_unresolved_layout_remains_visible_and_cannot_open(qtbot, tmp_path):
    registry = builtin_studies()
    store = StudyLayoutStore(registry, tmp_path / "layouts.json")
    layout = default_layout(registry, "srp_pfr_ip_flop", "My layout")
    store.save(layout)
    import json

    data = json.loads(store.read()["my layout"])
    data["panels"][0]["id"] = "removed_metric"
    store.path.write_text(json.dumps({"my layout": json.dumps(data)}))
    dialog = StudyLayoutLibrary(store)
    qtbot.addWidget(dialog)
    assert "Missing panel" in dialog.list.item(0).text()
    dialog.open_selected()
    assert dialog.selected_layout is None
    assert "Missing panel" in dialog.notice.text()


def test_editor_rejects_empty_selection(qtbot):
    registry = builtin_studies()
    layout = default_layout(registry, "srp_pfr_ip_flop", "Layout")
    editor = StudyLayoutEditor(replace(layout, min_sample=0), registry)
    qtbot.addWidget(editor)
    for i in range(editor.panels.count()):
        editor.panels.item(i).setCheckState(Qt.CheckState.Unchecked)
    editor.accept_layout()
    assert editor.result_layout is None
    assert "at least one" in editor.notice.text()


def test_keyboard_can_exclude_and_reorder_panels(qtbot):
    registry = builtin_studies()
    initial = default_layout(registry, "srp_pfr_ip_flop", "Keyboard")
    editor = StudyLayoutEditor(initial, registry)
    qtbot.addWidget(editor)
    editor.show()
    editor.panels.setFocus()
    editor.panels.setCurrentRow(0)
    qtbot.keyClick(editor.panels, Qt.Key.Key_Space)
    qtbot.keyClick(editor.panels, Qt.Key.Key_Down)
    editor.move_panel(-1)
    editor.accept_layout()
    assert editor.result_layout is not None
    assert editor.result_layout.panels[0].id == initial.panels[1].id
    assert initial.panels[0].id not in {p.id for p in editor.result_layout.panels}
