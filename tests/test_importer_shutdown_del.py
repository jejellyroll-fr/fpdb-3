"""An importer freed at interpreter shutdown must not print a traceback (#1079).

When an Importer is still alive at shutdown and its module outlives the final
garbage collection, CPython sets the module's globals to None before the
importer is freed. ``Importer.__del__`` used to close its ZMQ sender anyway:
``zmq.LINGER`` raised AttributeError, and ``except ZMQ_CLOSE_ERRORS`` (None by
then) turned it into "TypeError: catching classes that do not inherit from
BaseException is not allowed", printed as "Exception ignored in __del__" by
every pytest-xdist worker that had leaked one.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock

from fpdb_3_legacy import Importer as ImporterModule

REPO_ROOT = Path(__file__).resolve().parents[1]

# Recreates the shutdown order: a holder module imported before the importer
# module is wiped after it, so the importer it holds is freed once the importer
# module's globals are already None. The extra references are invisible to the
# collector, as references held by a C extension are, so both modules survive
# the shutdown collection and are wiped instead of being collected.
LEAK_AT_SHUTDOWN = """
import ctypes
import sys
import types

holder = types.ModuleType("leak_holder")
sys.modules["leak_holder"] = holder

from fpdb_3_legacy import Importer as M

ctypes.pythonapi.Py_IncRef(ctypes.py_object(M))
ctypes.pythonapi.Py_IncRef(ctypes.py_object(holder))

importer = M.Importer.__new__(M.Importer)
importer.zmq_sender = M.ZMQSender()
importer.database = None
holder.importer = importer
del importer
print("leaked")
"""


def test_importer_left_alive_at_shutdown_prints_no_traceback() -> None:
    env = dict(os.environ)
    # The child must import this checkout's module, not another one on the path.
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(REPO_ROOT), env.get("PYTHONPATH")]))
    env["FPDB_HUD_NOTIFY"] = "0"
    command = [sys.executable, "-c", LEAK_AT_SHUTDOWN]
    result = subprocess.run(  # nosemgrep
        command, capture_output=True, text=True, env=env, cwd=REPO_ROOT, timeout=120, check=False
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "leaked"
    assert "Exception ignored" not in result.stderr
    assert "Traceback" not in result.stderr


def test_del_skips_cleanup_while_the_interpreter_finalizes(monkeypatch) -> None:
    importer = ImporterModule.Importer.__new__(ImporterModule.Importer)
    sender = importer.zmq_sender = MagicMock()
    database = importer.database = MagicMock()
    monkeypatch.setattr(ImporterModule.Importer, "_is_finalizing", staticmethod(lambda: True))

    del importer  # the last reference: CPython runs __del__ here

    sender.close.assert_not_called()
    database.cleanup_connections.assert_not_called()


def test_del_still_cleans_up_during_normal_runtime() -> None:
    importer = ImporterModule.Importer.__new__(ImporterModule.Importer)
    sender = importer.zmq_sender = MagicMock()
    database = importer.database = MagicMock()

    del importer

    sender.close.assert_called_once_with()
    database.cleanup_connections.assert_called_once_with()


def test_del_swallows_a_failing_sender_close(monkeypatch) -> None:
    importer = ImporterModule.Importer.__new__(ImporterModule.Importer)
    sender = importer.zmq_sender = MagicMock()
    sender.close.side_effect = AttributeError("'NoneType' object has no attribute 'LINGER'")
    database = importer.database = MagicMock()
    # An exception escaping __del__ goes to sys.unraisablehook, not to the caller.
    unraisable: list[object] = []
    monkeypatch.setattr(sys, "unraisablehook", unraisable.append)

    del importer

    assert not unraisable
    sender.close.assert_called_once_with()
    database.cleanup_connections.assert_called_once_with()
