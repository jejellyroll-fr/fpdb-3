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
from types import CodeType, FunctionType, MethodType
from typing import Any
from unittest.mock import MagicMock, Mock

import pytest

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
