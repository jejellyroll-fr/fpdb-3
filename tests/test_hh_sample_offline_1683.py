"""Exercise the sample UI and its real workers with Python network/DB access denied."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

GUARD = '''
import os
import sys
from pathlib import Path

root = Path(os.environ["FPDB_SAMPLE_PROBE_ROOT"])
(root / ("started-" + str(os.getpid()))).touch()

def audit(event, args):
    if event in {"socket.connect", "socket.getaddrinfo", "sqlite3.connect"}:
        (root / ("denied-" + str(os.getpid()))).touch()
        raise PermissionError("External access is disabled in this probe")

sys.addaudithook(audit)
'''


@pytest.mark.qt
def test_scaled_sample_and_workers_do_not_connect_or_open_database(tmp_path):
    guard = tmp_path / "guard"
    guard.mkdir()
    (guard / "sitecustomize.py").write_text(GUARD, encoding="utf-8")
    data = tmp_path / "data"
    data.mkdir()
    env = dict(os.environ)
    env.update(
        FPDB_SAMPLE_PROBE_ROOT=str(tmp_path), FPDB_DATA_DIR=str(data),
        PYTHONPATH=os.pathsep.join((str(guard), str(ROOT))),
        QT_QPA_PLATFORM=os.environ.get("FPDB_SAMPLE_PROBE_QPA", "offscreen"),
        QT_SCALE_FACTOR="2", PYTHONDONTWRITEBYTECODE="1",
        HOME=str(data), USERPROFILE=str(data), APPDATA=str(data), LOCALAPPDATA=str(data),
        XDG_CONFIG_HOME=str(data), XDG_DATA_HOME=str(data),
    )
    result = subprocess.run(  # nosec B603  # nosemgrep - fixed Python probe
        [sys.executable, "-m", "tests.probe_hh_sample_offline"], cwd=ROOT, env=env,
        capture_output=True, text=True, timeout=180, check=False,
    )
    assert result.returncode == 0, result.stderr
    assert len(list(tmp_path.glob("started-*"))) >= 4  # parent and three real preview workers
    assert not list(tmp_path.glob("denied-*"))
    assert not [path for path in data.rglob("*") if path.suffix in {".db", ".sqlite", ".sqlite3"}]
