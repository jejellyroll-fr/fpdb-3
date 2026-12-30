"""Check French study text in the actual Explorer widgets."""

import gettext
from io import BytesIO
from pathlib import Path

import pytest

from fpdb_3_legacy import i18n_compile
from fpdb_3_legacy.GuiStudyExplorer import GuiStudyExplorer

pytestmark = pytest.mark.qt


def test_french_catalog_reaches_list_preview_and_panel_picker(qtbot, tmp_path, monkeypatch):
    po = Path(__file__).resolve().parents[2] / "locale/fpdb-fr_FR.po"
    translation = gettext.GNUTranslations(BytesIO(i18n_compile.generate_mo(i18n_compile.parse_po(po))))
    monkeypatch.setattr("builtins._", translation.gettext, raising=False)
    explorer = GuiStudyExplorer(state_path=tmp_path / "history.json")
    qtbot.addWidget(explorer)
    explorer.show()
    assert explorer.study_rows.select_id("srp_pfr_ip_flop")
    study = explorer.model.registry.get("srp_pfr_ip_flop")
    assert explorer.detail.title.text() == translation.gettext(study.title)
    assert explorer.detail.description.text() == translation.gettext(study.description)
    assert explorer.detail.panels.item(0).text() == translation.gettext(study.panels[0].title)
    explorer.search_edit.setText("défenseur")
    assert explorer.study_list.count() > 0
