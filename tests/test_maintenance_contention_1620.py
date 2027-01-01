"""Run an actual disposable HUD rebuild while another process probes the lock."""

import os
import subprocess  # nosec B404
import sys
from functools import partial
from types import MethodType, SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from fpdb_3_legacy import interlocks
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from tests.test_maintenance_lock import _method
from tests.test_stars_room_boundaries_2163 import history

PROBE = """
import os
from fpdb_3_legacy import interlocks
interlocks.LOCK_FILE_DIRECTORY = os.environ['FPDB_TEST_LOCK_DIR']
interlocks.owner_file_path = lambda name: os.path.join(interlocks.LOCK_FILE_DIRECTORY, name + '.owner')
lock = interlocks.InterProcessLock(os.environ['FPDB_TEST_LOCK_NAME'])
acquired = lock.acquire('child probe')
if acquired:
    lock.release()
raise SystemExit(0 if acquired else 3)
"""


def _probe(directory, name):
    env = {**os.environ, "FPDB_TEST_LOCK_DIR": str(directory), "FPDB_TEST_LOCK_NAME": name,
           "PYTHONDONTWRITEBYTECODE": "1"}
    result = subprocess.run([sys.executable, "-c", PROBE], env=env, capture_output=True, timeout=15, check=False)  # noqa: S603  # nosec B603  # nosemgrep - fixed probe
    assert result.returncode in (0, 3), result.stderr.decode(errors="replace")
    return result.returncode == 0


def test_real_hud_rebuild_releases_after_failure_and_retries(tmp_path, monkeypatch, importer, fresh_db):
    source = tmp_path / "synthetic.txt"
    source.write_text(history("PokerStars", 1001), encoding="utf-8")
    assert importer.addImportFile(str(source), source_declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE))
    assert importer.runImport()[0] == 1
    monkeypatch.setattr(interlocks, "LOCK_FILE_DIRECTORY", str(tmp_path))
    monkeypatch.setattr(interlocks, "owner_file_path", lambda name: str(tmp_path / f"{name}.owner"))
    name = f"fpdb_maintenance_write_{uuid4().hex}"
    shared = interlocks.InterProcessLock(name)
    namespace = {key: MagicMock() for key in (
        "QDialog", "QVBoxLayout", "QHBoxLayout", "QLabel", "QDateEdit", "QDate", "QPushButton", "QDialogButtonBox", "log"
    )}
    namespace.update(_=str, partial=partial)
    namespace["QDialog"].return_value.exec.return_value = True
    namespace["QDateEdit"].return_value.date.return_value.toString.return_value = "2000-01-01"
    window = SimpleNamespace(lock=shared, lockTakenBy=None, db=fresh_db, warning_box=MagicMock(),
                             _fpdb__calendar_dialog=MagicMock())
    for method in ("obtain_global_lock", "release_global_lock"):
        setattr(window, method, MethodType(_method(method, namespace), window))
    action = MethodType(_method("dia_recreate_hudcache", namespace), window)
    rebuild = fresh_db.rebuild_cache
    calls = []

    def rebuild_with_contention(*args, **kwargs):
        assert not _probe(tmp_path, name)
        assert (tmp_path / f"{name}.owner").read_text() == "dia_recreate_hudcache"
        rebuild(*args, **kwargs)
        calls.append(True)
        if len(calls) == 1:
            raise RuntimeError("synthetic failure after rebuild")

    monkeypatch.setattr(fresh_db, "rebuild_cache", rebuild_with_contention)
    try:
        assert shared.acquire("active import")
        action(None)
        assert not calls and shared.heldBy == "active import"
        shared.release()
        with pytest.raises(RuntimeError, match="synthetic failure"):
            action(None)
        assert _probe(tmp_path, name)
        assert window.lockTakenBy is None
        action(None)
        assert len(calls) == 2 and _probe(tmp_path, name)
        cursor = fresh_db.get_cursor()
        cursor.execute("SELECT COALESCE(SUM(n),0) FROM HudCache")
        assert cursor.fetchone()[0] == 2
    finally:
        shared.release()
