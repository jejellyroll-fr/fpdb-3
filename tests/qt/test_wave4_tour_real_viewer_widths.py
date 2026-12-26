"""Independent French/English Qt geometry check on the real viewer."""

import builtins
import gettext
import pathlib
import shutil
import subprocess

import pytest
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QScrollArea

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


@pytest.fixture(params=["en", "fr"], autouse=True)
def language(request, monkeypatch, tmp_path):
    if request.param == "en":
        monkeypatch.setattr(builtins, "_", lambda text: text, raising=False)
    else:
        if shutil.which("msgfmt") is None:
            pytest.skip("French translation test requires msgfmt")
        target = tmp_path / "fr.mo"
        subprocess.run(["msgfmt", "-o", str(target), "locale/fpdb-fr_FR.po"], check=True, capture_output=True)
        with target.open("rb") as source:
            translation = gettext.GNUTranslations(source)
        monkeypatch.setattr(builtins, "_", translation.gettext, raising=False)
    return request.param


@pytest.fixture
def real_viewer(qtbot, tmp_path):
    from unittest.mock import patch

    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.GuiTourHandViewer import TourHandViewer
    from tests.helpers import analytics_golden as golden

    config_path = tmp_path / "HUD_config.xml"
    config_path.write_bytes(pathlib.Path("HUD_config.xml.example").read_bytes())
    config = golden.build_config(tmp_path, config_file=config_path)
    db = Database(config)
    db.recreate_tables()
    try:
        with patch("fpdb_3_legacy.GuiTourHandViewer.Database.Database", return_value=db):
            widget = TourHandViewer(config, db.sql, None)
        qtbot.addWidget(widget)
        yield widget
    finally:
        db.disconnect()


@pytest.mark.parametrize("width,height", [(960, 1040), (900, 620), (768, 620), (683, 620), (640, 620)])
def test_translated_filter_controls_fit(qtbot, real_viewer, language, width, height):
    viewer = real_viewer
    viewer.resize(width, height)
    viewer.show()
    qtbot.wait(80)
    area = viewer.findChild(QScrollArea, "tourHandViewerQuickFilters")
    viewport = area.viewport()
    assert viewer.width() <= width and viewer.height() <= height
    print(
        language,
        width,
        "viewport",
        viewport.width(),
        "review",
        viewer.review_bar.width(),
        [b.text() for b in viewer.review_bar.buttons.values()],
    )
    if language == "fr":
        assert "Toutes les mains" in [b.text() for b in viewer.review_bar.buttons.values()]
    for control in (*viewer.review_bar.buttons.values(), viewer.flag_tags, viewer.row_tags):
        area.ensureWidgetVisible(control, 0, 0)
        qtbot.wait(20)
        pos = control.mapTo(viewport, QPoint(0, 0))
        assert 0 <= pos.x() and pos.x() + control.width() <= viewport.width()
        assert 0 <= pos.y() and pos.y() + control.height() <= viewport.height()


def test_real_splitter_minimum_diagnostic(qtbot, real_viewer, language):
    viewer = real_viewer
    viewer.resize(640, 620)
    viewer.show()
    qtbot.wait(80)
    area = viewer.findChild(QScrollArea, "tourHandViewerQuickFilters")
    print(
        "DIAGNOSTIC",
        language,
        "actual",
        viewer.size(),
        "minimum",
        viewer.minimumSize(),
        "hint",
        viewer.minimumSizeHint(),
        "sizes",
        viewer.sizes(),
        "children",
        [
            (viewer.widget(i).minimumSize(), viewer.widget(i).minimumSizeHint(), viewer.widget(i).size())
            for i in range(2)
        ],
        "quick",
        area.minimumSize(),
        area.viewport().size(),
        "review",
        viewer.review_bar.minimumSizeHint(),
    )
