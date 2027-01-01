"""Edit a multi-panel study backed by an installed stat pack."""

import pytest
from PySide6.QtCore import Qt

from fpdb_3_legacy import stat_packs, study_layout_gallery
from fpdb_3_legacy.GuiStudyLayouts import StudyLayoutEditor, default_layout
from fpdb_3_legacy.mixed_game_studies import study_explorer_registry
from tests.helpers import pack_gallery as gallery_fixtures

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


def test_custom_stat_dashboard_keyboard_round_trip(qtbot, tmp_path):
    archive = gallery_fixtures.stat_pack(tmp_path, "example.stats")
    stat_packs.install_pack(archive, tmp_path / "packs")
    registry = study_explorer_registry(packs_dir=tmp_path / "packs")
    initial = default_layout(registry, "stats-example.stats", "Custom statistics")
    editor = StudyLayoutEditor(initial, registry)
    qtbot.addWidget(editor)
    editor.show()
    editor.panels.setFocus()
    editor.panels.setCurrentRow(1)
    qtbot.keyClick(editor.panels, Qt.Key.Key_Up)
    assert editor.panels.currentRow() == 0
    qtbot.keyClick(editor.panels, Qt.Key.Key_Down)
    editor.move_panel(-1)
    editor.accept_layout()
    result = editor.result_layout
    assert result is not None and result.panels[0].id == initial.panels[1].id
    data = study_layout_gallery.package_bytes(result, "example.study", "1.0.0", registry=registry)
    assert study_layout_gallery.read_package(data, registry=registry)[2] == result
