"""The Winamax positioning sidecar never enters the import queue."""

from __future__ import annotations

import shutil
from pathlib import Path
from unittest.mock import Mock

import pytest

from fpdb_3_legacy.Importer import is_valid_import_file

ROOT = Path(__file__).resolve().parents[1]
WINAMAX_HAND = ROOT / "regression-test-files/cash/Winamax/Flop/PLO-5max-EUR-2.00-4.00-201412.sb.oop.txt"


@pytest.mark.parametrize("name", [
    "winamax_positioning_file.dat", "WINAMAX_POSITIONING_FILE.DAT", "Winamax_Positioning_File.DaT",
])
def test_only_the_exact_positioning_basename_is_ignored(tmp_path: Path, name: str) -> None:
    nested = tmp_path / "nested" / name
    assert not is_valid_import_file(str(nested))
    for path in (
        tmp_path / "my_winamax_positioning_file.dat",
        tmp_path / name / "history.txt",
        tmp_path / "GameHistory.dat",
        tmp_path / "another.dat",
    ):
        assert is_valid_import_file(str(path))


def test_direct_selection_does_not_identify_or_cache_positioning_file(importer, tmp_path: Path, monkeypatch) -> None:
    sidecar = tmp_path / "WINAMAX_POSITIONING_FILE.DAT"
    sidecar.write_bytes(b"positioning data")
    identify = Mock(side_effect=AssertionError("sidecar reached site identification"))
    monkeypatch.setattr(importer.idsite, "processFile", identify)

    assert not importer.addImportFile(str(sidecar))
    assert not importer.addBulkImportImportFileOrDir(str(sidecar))
    assert str(sidecar) not in importer.failed_files
    assert importer.filelist == {}
    assert importer.runImport()[:5] == (0, 0, 0, 0, 0)
    identify.assert_not_called()
    assert sidecar.read_bytes() == b"positioning data"


def test_recursive_monitored_scan_ignores_changed_sidecar_and_imports_neighbor_once(
    importer, fresh_db, tmp_path: Path, monkeypatch,
) -> None:
    # A directory with the sidecar's name must still be traversed.
    folder = tmp_path / "histories" / "winamax_positioning_file.dat"
    folder.mkdir(parents=True)
    sidecar = folder / "Winamax_Positioning_File.DaT"
    sidecar.write_bytes(b"original position")
    hand = folder / WINAMAX_HAND.name
    shutil.copyfile(WINAMAX_HAND, hand)
    identify = Mock(wraps=importer.idsite.processFile)
    monkeypatch.setattr(importer.idsite, "processFile", identify)
    importer.caller = Mock()

    importer.addImportDirectory(str(tmp_path / "histories"), monitor=True)
    importer.runUpdated()
    sidecar.write_bytes(b"updated position data")
    importer.runUpdated()
    importer.runUpdated()

    assert set(importer.filelist) == {str(hand)}
    assert str(sidecar) not in importer.failed_files
    assert [call.args[0] for call in identify.call_args_list] == [str(hand)]
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT COUNT(*) FROM Hands")
    assert cursor.fetchone()[0] == 1
    assert sidecar.read_bytes() == b"updated position data"

    importer.clearFileList()
    assert importer.addBulkImportImportFileOrDir(str(tmp_path / "histories"))
    stored, duplicates, partial, skipped, errors, _ = importer.runImport()
    assert (stored, duplicates, partial, skipped, errors) == (0, 1, 0, 0, 0)
    assert all(call.args[0] != str(sidecar) for call in identify.call_args_list)
