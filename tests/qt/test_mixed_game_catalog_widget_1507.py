"""Exercise the optional HUD filter in the real Qt catalogue widget."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytestmark = pytest.mark.qt


def test_variant_filter_and_reset(qtbot):
    from fpdb_3_legacy.modern_hud_preferences.stat_catalog import build_catalog
    from fpdb_3_legacy.modern_hud_preferences.stat_catalog_widget import StatCatalogWidget

    widget = StatCatalogWidget(build_catalog(), mixed_games=True)
    qtbot.addWidget(widget)
    assert widget.game_scope.currentData() == ""
    widget.game_scope.setCurrentIndex(widget.game_scope.findData("badugi"))
    names = {entry.name for entry in widget.shown_entries()}
    assert "pat_3" in names and "d5_1" not in names and "vpip" not in names
    assert widget.select_key("analytics:pat_3")
    with qtbot.waitSignal(widget.stat_activated, timeout=1000) as signal:
        widget.activate_current()
    assert signal.args == ["analytics:pat_3"]
    widget.game_scope.setCurrentIndex(widget.game_scope.findData("fivedraw"))
    assert "pat_3" not in {entry.name for entry in widget.shown_entries()}
    widget.game_scope.setCurrentIndex(0)
    assert "vpip" in {entry.name for entry in widget.shown_entries()}


def test_selected_mixed_stat_survives_editor_save(tmp_path, monkeypatch):
    from tests.helpers.hud_editor import config_copy, open_editor, reload_stat_set, select_profile

    path = config_copy(tmp_path, [])
    dialog, modals = open_editor(path, monkeypatch)
    profile = select_profile(dialog, "holdem_ring")
    widget = dialog.stat_catalog_widget
    widget.game_scope.setCurrentIndex(widget.game_scope.findData("badugi"))
    assert widget.select_key("analytics:pat_3")
    widget.activate_current()
    added = next(stat for stat in profile["stats"] if stat["stat"] == "pat_3")
    dialog.save_changes()
    assert not [message for message in modals.messages if message[0] == "critical"]
    saved = reload_stat_set(path, "holdem_ring").stats[(added["row"], added["col"])]
    assert (saved.stat_name, saved.data_source) == ("pat_3", "analytics")


def test_variant_tooltip_uses_the_active_locale(qtbot):
    from fpdb_3_legacy.localized_formats import get_format_locale, set_format_locale
    from fpdb_3_legacy.modern_hud_preferences.stat_catalog_widget import StatCatalogWidget

    previous = get_format_locale()
    try:
        set_format_locale("fr_FR")
        widget = StatCatalogWidget(mixed_games=True)
        qtbot.addWidget(widget)
        widget.game_scope.setCurrentIndex(widget.game_scope.findData("27_3draw"))
        assert widget.select_key("analytics:pat_2")
        assert "Deuxième tirage" in widget.tree.currentItem().toolTip(0)
    finally:
        set_format_locale(previous)


def test_switching_variant_clears_an_incompatible_selection_and_drag(qtbot):
    from fpdb_3_legacy.modern_hud_preferences.stat_catalog_widget import StatCatalogWidget, keys_from_mime

    widget = StatCatalogWidget(mixed_games=True)
    qtbot.addWidget(widget)
    widget.show()
    widget.game_scope.setCurrentIndex(widget.game_scope.findData("badugi"))
    widget.set_filter("pat_3")
    assert widget.select_key("analytics:pat_3")
    selected = widget.tree.currentItem()
    assert keys_from_mime(widget.tree.mimeData([selected])) == ["analytics:pat_3"]

    widget.game_scope.setCurrentIndex(widget.game_scope.findData("fivedraw"))
    assert widget.search.text() == "pat_3"
    assert widget.current_key() is None
    assert keys_from_mime(widget.tree.mimeData(widget.tree.selectedItems())) == []
    assert not widget.select_key("analytics:pat_3")
    with qtbot.assertNotEmitted(widget.stat_activated):
        widget.activate_current()

    widget.game_scope.setCurrentIndex(widget.game_scope.findData("badugi"))
    assert widget.current_key() is None
    assert widget.select_key("analytics:pat_3")
    with qtbot.waitSignal(widget.stat_activated, timeout=1000) as signal:
        widget.activate_current()
    assert signal.args == ["analytics:pat_3"]


def test_catalog_controls_have_localized_accessible_names(qtbot, monkeypatch, tmp_path):
    import builtins
    import gettext
    import shutil
    from pathlib import Path

    from PySide6.QtCore import Qt

    from fpdb_3_legacy.i18n_compile import compile_locale
    from fpdb_3_legacy.modern_hud_preferences.stat_catalog_widget import StatCatalogWidget

    translations = {
        "Search stats": "Rechercher des stats",
        "Filter optional mixed-game stats by variant": "Filtrer les statistiques facultatives par variante",
        "Open the glossary page of the selected stat": "Ouvrir la page du glossaire de la statistique sélectionnée",
        "Available Stats": "Statistiques disponibles",
    }
    catalog = Path(__file__).resolve().parents[2] / "locale" / "fpdb-fr_FR.po"
    shutil.copyfile(catalog, tmp_path / catalog.name)
    compile_locale(tmp_path, "fr_FR")
    translation = gettext.translation("fpdb", localedir=tmp_path, languages=["fr_FR"])
    monkeypatch.setattr(builtins, "_", translation.gettext, raising=False)
    widget = StatCatalogWidget(mixed_games=True)
    qtbot.addWidget(widget)
    widget.resize(380, 420)
    widget.show()
    assert widget.search.accessibleName() == translations["Search stats"]
    assert widget.game_scope.accessibleName() == translations["Filter optional mixed-game stats by variant"]
    assert widget.help_button.accessibleName() == translations["Open the glossary page of the selected stat"]
    assert widget.tree.accessibleName() == translations["Available Stats"]
    widget.game_scope.setFocus()
    qtbot.keyClick(widget.game_scope, Qt.Key.Key_Down)
    assert widget.game_scope.currentIndex() == 1
    assert widget.game_scope.isVisibleTo(widget)
