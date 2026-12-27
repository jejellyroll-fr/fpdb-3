"""Ring player filters keep translated actions clear of the minimum-hands field (#951)."""

import gettext
import io
from pathlib import Path
from unittest.mock import patch

import pytest

import fpdb_3_legacy.Filters as filters_module
from fpdb_3_legacy.filter_row import WrappingButton
from fpdb_3_legacy.i18n_compile import generate_mo, parse_po
from fpdb_3_legacy.ThemeManager import ThemeManager
from tests.helpers.qt_application_state import application_state
from tools import report_screens as screens
from tools.report_corpus import build_corpus

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


@pytest.mark.parametrize("language", ("fr_FR", "long"))
def test_ring_minimum_hands_does_not_overlap_refresh(tmp_path, language) -> None:
    corpus = build_corpus(tmp_path)
    if language == "fr_FR":
        catalog = Path(__file__).resolve().parents[2] / "locale" / "fpdb-fr_FR.po"
        translator = gettext.GNUTranslations(io.BytesIO(generate_mo(parse_po(catalog))))
        translation = patch.object(filters_module, "_", side_effect=translator.gettext)
    else:
        translation = screens.long_translations()
    manager = ThemeManager()
    theme = manager.get_qt_material_theme()
    with application_state(), translation:
        try:
            manager.set_qt_material_theme("light_teal.xml", save=False)
            report = screens.assemble("ring player stats", corpus)
            try:
                report.show(1024, 640)
                report.set_sidebar_width(146)
                for _ in range(4):
                    screens.settle()
                spin = report.page.filters.phands
                group = spin.parentWidget()
                buttons = group.findChildren(WrappingButton)
                assert len(buttons) == 1
                refresh = buttons[0]
                assert spin.isVisible() and refresh.isVisible()
                assert not spin.geometry().intersects(refresh.geometry()), (spin.geometry(), refresh.geometry())
                assert group.rect().contains(spin.geometry())
                assert group.rect().contains(refresh.geometry())
            finally:
                screens.close(report)
        finally:
            manager.set_qt_material_theme(theme, save=False)
