from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtWidgets import QMessageBox

from fpdb_3_legacy.GuiAutoImport import GuiAutoImport, _unique_history_folder
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind, load_hand_provenance
from tests.test_stars_room_boundaries_2163 import history


def test_folder_declaration_applies_to_new_and_growing_files(tmp_path, importer, fresh_db):
    folder = tmp_path / "histories"
    folder.mkdir()
    path = folder / "first.txt"
    path.write_text(history("PokerStars", 1001))
    key = ("PokerStars.FR", "hh")
    declaration = SourceDeclaration(key[0], SourceKind.NATIVE)
    importer.caller = Mock()
    importer.addImportDirectory(str(folder), monitor=True, site=key, source_declaration=declaration)
    assert importer.filelist[str(path)].source_declaration == declaration
    importer.runUpdated()
    importer.runUpdated()
    with path.open("a") as stream:
        stream.write("\n" + history("PokerStars", 1002))
    second = folder / "second.txt"
    second.write_text(history("PokerStars", 1003))
    importer.runUpdated()
    importer.runUpdated()
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id, sourceResolved FROM Hands ORDER BY siteHandNo")
    rows = cursor.fetchall()
    cursor.close()
    assert len(rows) == 3 and all(row[1] for row in rows)
    assert all(load_hand_provenance(fresh_db, row[0]).room == key[0] for row in rows)
    importer.removeImportDirectory(str(folder), site=key)
    assert key not in importer.dir_source_declarations


def test_overlapping_or_missing_folders_cannot_be_declared(tmp_path):
    key = ("PokerStars.FR", "hh")
    other = ("PokerStars.COM", "hh")
    assert _unique_history_folder(key, {key: tmp_path / "a", other: tmp_path / "b"})
    assert not _unique_history_folder(key, {key: tmp_path, other: tmp_path / "a"})
    assert not _unique_history_folder(key, {key: tmp_path, other: tmp_path})
    assert not _unique_history_folder(key, {other: tmp_path})


def test_changed_folder_revokes_declaration_and_reinstalls_watch(tmp_path):
    key = ("PokerStars.FR", "hh")
    old, new = tmp_path / "old", tmp_path / "new"
    declaration = SourceDeclaration(key[0], SourceKind.NATIVE)
    gui = SimpleNamespace()
    gui.doAutoImportBool = True
    gui.cli = True
    gui.config = Mock(spec=[])
    gui.importer = Mock()
    gui.addText = Mock()
    gui._native_folder_declarations = {key: (Path(old).resolve(), declaration)}
    gui._configured_import_directories = Mock(return_value={key: str(new)})
    gui.importer.dirlist = {key: [str(old), "passthrough"]}
    gui.importer.dir_source_declarations = {key: declaration}
    GuiAutoImport.updatePaths(gui)
    assert not gui._native_folder_declarations
    gui.importer.removeImportDirectory.assert_called_once_with(str(old), site=key)
    gui.importer.addImportDirectory.assert_called_once_with(str(new), monitor=True, site=key)


@pytest.mark.parametrize("room", ["PokerStars.FR", "Winamax", "PMU Poker"])
def test_gui_requires_confirmation_and_records_only_selected_folder(tmp_path, monkeypatch, room):
    key = (room, "hh")
    gui = SimpleNamespace(
        doAutoImportBool=False, _stop_cleanup_pending=False, config=None,
        _configured_import_directories=Mock(return_value={key: str(tmp_path)}),
        _native_folder_declarations={}, _update_declared_folder_status=Mock(),
    )
    monkeypatch.setattr("fpdb_3_legacy.GuiAutoImport.QInputDialog.getItem", lambda *args: (args[3][1], True))
    monkeypatch.setattr("fpdb_3_legacy.GuiAutoImport.QMessageBox.question", lambda *args: QMessageBox.StandardButton.No)
    GuiAutoImport._declare_native_folder(gui)
    assert not gui._native_folder_declarations
    monkeypatch.setattr("fpdb_3_legacy.GuiAutoImport.QMessageBox.question", lambda *args: QMessageBox.StandardButton.Yes)
    GuiAutoImport._declare_native_folder(gui)
    assert gui._native_folder_declarations == {key: (tmp_path.resolve(), SourceDeclaration(key[0], SourceKind.NATIVE))}


def test_summary_watch_also_blocks_overlapping_declaration(tmp_path):
    key = ("PokerStars.FR", "hh")
    assert not _unique_history_folder(key, {key: tmp_path / "hands", ("Other", "ts"): tmp_path})


def test_filename_does_not_establish_origin(tmp_path, importer, fresh_db):
    paths = [tmp_path / "PokerStars.FR.txt", tmp_path / "unrelated.txt"]
    for i, path in enumerate(paths):
        path.write_text(history("PokerStars", 1001 + i), encoding="utf-8")
        assert importer.addImportFile(str(path))
        assert importer.filelist[str(path)].source_declaration is None
    importer.runImport()
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT sourceResolved FROM Hands")
    assert all(not row[0] for row in cursor.fetchall())
    cursor.close()


def test_folder_declaration_does_not_override_explicit_file_or_foreign_hand(tmp_path, importer, fresh_db):
    folder = tmp_path / "hands"
    folder.mkdir()
    path = folder / "mixed.txt"
    path.write_text("\n".join([history("PokerStars", 1001), history("PokerBros", 1002)]), encoding="utf-8")
    native = SourceDeclaration("PokerStars.FR", SourceKind.NATIVE)
    explicit = SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)
    assert importer.addImportFile(str(path), source_declaration=explicit, folder_source_declaration=native)
    assert importer.filelist[str(path)].source_declaration == explicit
    importer.runImport()
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT siteHandNo FROM Hands ORDER BY siteHandNo")
    assert cursor.fetchall() == [(1001,)]
    cursor.close()


def test_reregistered_watch_refreshes_existing_file_declaration(tmp_path, importer):
    path = tmp_path / "hands.txt"
    path.write_text(history("PokerStars", 1001), encoding="utf-8")
    key = ("PokerStars.FR", "hh")
    first = SourceDeclaration("PokerStars.FR", SourceKind.NATIVE)
    importer.addImportDirectory(str(tmp_path), monitor=True, site=key, source_declaration=first)
    assert importer.filelist[str(path)].source_declaration == first
    importer.addImportDirectory(str(tmp_path), monitor=True, site=key, source_declaration=None)
    assert importer.filelist[str(path)].source_declaration is None
