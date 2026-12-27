"""Run the real desktop scenarios on the Windows Qt platform plugin."""

import os
import subprocess
import sys
from pathlib import Path

if sys.platform == "win32":

    def test_windows_native_parser_debugger(tmp_path):
        root = Path(__file__).resolve().parents[1]
        env = os.environ.copy()
        for key in list(env):
            if key.startswith(("COV_CORE_", "COVERAGE_")) or key in (
                "PYTEST_ADDOPTS",
                "PYTEST_DISABLE_PLUGIN_AUTOLOAD",
            ):
                env.pop(key)
        for key in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA"):
            directory = tmp_path / key
            directory.mkdir()
            env[key] = str(directory)
        env["QT_QPA_PLATFORM"] = "windows"
        env["QT_API"] = "pyside6"
        script = (
            "from PySide6.QtWidgets import QApplication; "
            "app = QApplication([]); "
            "assert app.platformName() == 'windows', app.platformName(); "
            "import pytest; "
            "raise SystemExit(pytest.main(['-o', 'addopts=', '-q', 'tests/qt/test_parser_debugger_dialog.py']))"
        )
        result = subprocess.run(
            [sys.executable, "-c", script], cwd=root, env=env, capture_output=True, text=True, timeout=600, check=False
        )
        assert result.returncode == 0, result.stdout + "\n" + result.stderr
