"""A database maintenance action that fails must still release the global lock (#969).

Left held, the lock makes every later maintenance window refuse to open until fpdb is
restarted, which is when a user with a damaged database needs them most. The methods
come out of ``fpdb.pyw`` by AST (importing it pulls in the whole application) and
every Qt name is a mock.
"""

from __future__ import annotations

import ast
import sqlite3
from functools import partial
from pathlib import Path
from types import CodeType, FunctionType, MethodType, SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, Mock
from uuid import uuid4

import pytest

from fpdb_3_legacy import interlocks

SOURCE = Path(__file__).resolve().parents[1] / "fpdb_3_legacy" / "fpdb.pyw"


def _method(name: str, namespace: dict[str, Any]) -> FunctionType:
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"), filename=str(SOURCE))
    source_class = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "fpdb")
    source_class.bases = []
    source_class.body = [n for n in source_class.body if isinstance(n, ast.FunctionDef) and n.name == name]
    compiled = compile(ast.Module(body=[source_class], type_ignores=[]), str(SOURCE), "exec")
    class_code = next(item for item in compiled.co_consts if isinstance(item, CodeType))
    code = next(item for item in class_code.co_consts if isinstance(item, CodeType) and item.co_name == name)
    return FunctionType(code, namespace, name, (None,))


@pytest.mark.parametrize(
    ("dialog", "failing_step"),
    [
        ("dia_recreate_tables", "recreate_tables"),
        ("dia_recreate_hudcache", "rebuild_cache"),
        ("dia_rebuild_indexes", "rebuild_indexes"),
        ("dia_rebuild_indexes", "vacuumDB"),
        ("dia_rebuild_indexes", "analyzeDB"),
        ("dia_repair_hand_raises", "count_wrong_hand_raises"),
        ("dia_repair_hand_raises", "repair_hand_raises"),
        ("dia_repair_walk_chances", "count_wrong_walk_chances"),
        ("dia_repair_walk_chances", "repair_walk_chances"),
        ("dia_repair_blind_chances", "count_missing_blind_chances"),
        ("dia_repair_blind_chances", "repair_blind_chances"),
    ],
)
def test_a_failed_maintenance_action_releases_the_lock(dialog: str, failing_step: str) -> None:
    message_box = MagicMock()
    message_box.return_value.exec.return_value = message_box.Yes  # the user confirms
    namespace: dict[str, Any] = {
        name: MagicMock()
        for name in ("QDialog", "QVBoxLayout", "QHBoxLayout", "QLabel", "QDateEdit", "QDate", "QPushButton",
                     "QDialogButtonBox", "GuiBulkImport", "GuiAutoImport", "log")
    }  # fmt: skip
    namespace.update(QMessageBox=message_box, partial=partial, _=str)
    window = MagicMock()
    window.obtain_global_lock = Mock(return_value=True)
    window.release_global_lock = Mock()
    window.threads = []
    getattr(window.db, failing_step).side_effect = sqlite3.DatabaseError("database disk image is malformed")
    method = MethodType(_method(dialog, namespace), window)

    with pytest.raises(sqlite3.DatabaseError):
        method(None)

    window.release_global_lock.assert_called_once_with()


MAINTENANCE = (
    ("dia_recreate_tables", "recreate_tables"),
    ("dia_recreate_hudcache", "rebuild_cache"),
    ("dia_rebuild_analytics", "rebuild_subsystems"),
    ("dia_rebuild_indexes", "rebuild_indexes"),
    ("dia_repair_hand_raises", "repair_hand_raises"),
    ("dia_repair_walk_chances", "repair_walk_chances"),
    ("dia_repair_blind_chances", "repair_blind_chances"),
)


@pytest.mark.parametrize(("dialog", "write"), MAINTENANCE)
@pytest.mark.parametrize("outcome", ["busy", "cancel", "confirm"])
def test_maintenance_lock_lifecycle(tmp_path, monkeypatch, dialog, write, outcome):
    monkeypatch.setattr(interlocks, "LOCK_FILE_DIRECTORY", str(tmp_path))
    monkeypatch.setattr(interlocks, "owner_file_path", lambda name: str(tmp_path / f"{name}.owner"))
    name = f"fpdb_maintenance_{uuid4().hex}"
    shared = interlocks.InterProcessLock(name)
    contender = interlocks.InterProcessLock(name)
    box = MagicMock()
    box.Yes = 1
    box.No = 0
    box.return_value.exec.return_value = int(outcome == "confirm")
    namespace = {name: MagicMock() for name in (
        "QDialog", "QVBoxLayout", "QHBoxLayout", "QLabel", "QDateEdit", "QDate", "QPushButton",
        "QDialogButtonBox", "GuiBulkImport", "GuiAutoImport", "log",
    )}
    namespace["QDialog"].return_value.exec.return_value = int(outcome == "confirm")
    namespace.update(QMessageBox=box, partial=partial, _=str)
    window = SimpleNamespace(lock=shared, lockTakenBy=None, db=MagicMock(), config=MagicMock(), threads=[],
                             warning_box=MagicMock(), info_box=MagicMock(), _fpdb__calendar_dialog=MagicMock())
    for method in ("obtain_global_lock", "release_global_lock"):
        setattr(window, method, MethodType(_method(method, namespace), window))
    action = MethodType(_method(dialog, namespace), window)
    writes = []

    def perform_write(*_args, **_kwargs):
        assert shared.heldBy and not contender.acquire("contender")
        assert (tmp_path / f"{name}.owner").read_text(encoding="utf-8") == shared.heldBy
        writes.append(write)
        return SimpleNamespace(rebuilt=1, scanned=1, failed=0) if write == "rebuild_subsystems" else 1

    if write == "rebuild_subsystems":
        from fpdb_3_legacy import analytics_lifecycle, analytics_rebuild

        monkeypatch.setattr(analytics_lifecycle, "rebuildable_subsystems", lambda _db: ["test"])
        monkeypatch.setattr(analytics_lifecycle, "subsystems_ahead_of_code", lambda _db: [])
        monkeypatch.setattr(analytics_rebuild, write, perform_write)
    else:
        getattr(window.db, write).side_effect = perform_write
    if outcome == "busy":
        assert shared.acquire("active import")
    try:
        action(None)
        assert writes == ([write] if outcome == "confirm" else [])
        if outcome != "confirm":
            for _, method in MAINTENANCE:
                getattr(window.db, method).assert_not_called()
            window.db.vacuumDB.assert_not_called()
            window.db.analyzeDB.assert_not_called()
        if outcome == "busy":
            assert window.db.mock_calls == []
            assert shared.heldBy == "active import"
            assert (tmp_path / f"{name}.owner").read_text(encoding="utf-8") == "active import"
            assert not contender.acquire("contender")
        else:
            assert window.lockTakenBy is None
            assert contender.acquire("contender")
    finally:
        shared.release()
        contender.release()
