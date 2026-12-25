"""Persisted decision parity on a disposable SQLite database.

The same workload can be run on newly started local PostgreSQL, MariaDB or
MySQL servers with tools/wave9_database_parity.py. No external DB is used.
"""

import subprocess
from pathlib import Path

import pytest

from tools.wave9_database_parity import _server, run_workload


def test_wave9_persisted_counts_survive_import_reimport_and_rebuild(tmp_path):
    with _server("sqlite", tmp_path) as params:
        report = run_workload(params, tmp_path)

    ledger = report["ledger"]
    keys = [(tuple(row["decision_id"]), row["metric"]) for row in ledger]
    assert len(keys) == len(set(keys))
    assert {row["metric"] for row in ledger} == {
        "bet_draw_advantage",
        "bet_draw_disadvantage",
        "bet_equal_draw",
        "bet_pat_vs_draw",
        "fold_vs_pat",
        "raise_pat_vs_draw",
        "check_raise_draw_disadvantage",
    }
    for rate in report["rates"]:
        rows = [
            row
            for row in ledger
            if all(row[key] == rate[key] for key in ("variant", "rule_version", "draw_number", "metric"))
        ]
        assert sum(row["state"] == "eligible" for row in rows) == rate["denominator"]
        assert sum(row["numerator"] is True for row in rows) == rate["numerator"]
        assert 0 <= rate["numerator"] <= rate["denominator"]
        if not rate["denominator"]:
            assert rate["rate"] is None
    for group in report["matrix"]:
        assert sum(group["multiway_counts"].values()) == group["decision_count"]
        assert sum(group["pairwise_cell_counts"].values()) == group["pairwise_cell_count"]


def test_unknown_mutation_selection_is_rejected_before_baseline(tmp_path, monkeypatch):
    from tools import wave9_mutations

    output = tmp_path / "result.json"
    for ids in ("unknown", "W9-01,typo", "", "W9-01,"):
        monkeypatch.setattr("sys.argv", [
            "wave9_mutations", "--repo", str(tmp_path), "--revision", "HEAD",
            "--output", str(output), "--only", ids,
        ])
        with pytest.raises(SystemExit) as exc:
            wave9_mutations.main()
        assert exc.value.code == 2
        assert not output.exists()


def test_mariadb_bootstrap_requires_socket_authentication(tmp_path, monkeypatch):
    from tools import wave9_database_parity as parity

    commands = []
    monkeypatch.setattr(parity, "_binary", lambda name: name)
    monkeypatch.setattr(parity, "_mariadb_admin", lambda: "local_tester")
    monkeypatch.setattr(parity.subprocess, "check_output", lambda *args, **kwargs: "11.8.9-MariaDB")
    monkeypatch.setattr(parity.subprocess, "run", lambda command, **kwargs: commands.append(command))
    parity._initialize_mysql("mariadb", "mariadbd", tmp_path / "data", None)
    [command] = commands
    assert "--auth-root-authentication-method=socket" in command
    assert "--auth-root-socket-user=local_tester" in command
    assert "--auth-root-authentication-method=normal" not in command


def test_mysql_rejects_unexpected_executable_before_probing(tmp_path, monkeypatch):
    from tools import wave9_database_parity as parity

    monkeypatch.setattr(parity, "_binary", lambda name: str(tmp_path / "bin" / "other"))
    monkeypatch.setattr(parity.subprocess, "check_output", lambda *a, **kw: pytest.fail("unexpected probe"))
    with pytest.raises(ValueError, match="mysqld"):
        with parity._server("mysql", tmp_path, "mysqld"):
            pytest.fail("unexpected launch")


@pytest.mark.parametrize("engine", ["postgresql", "mysql"])
@pytest.mark.parametrize("fail", [False, True])
def test_secret_transport(tmp_path, monkeypatch, engine, fail):
    """Observe both process launches without starting a service or using credentials."""
    from unittest.mock import MagicMock

    import pymysql

    from tools import wave9_database_parity as parity

    marker = "ac" * 24
    calls = []
    launches = []
    admin = MagicMock()

    def initialize(command, **kwargs):
        calls.append((command, kwargs))
        if fail:
            raise subprocess.CalledProcessError(1, command)

    def launch(command, **kwargs):
        launches.append((command, kwargs))
        return MagicMock()

    monkeypatch.setattr(parity, "_port", lambda: 55123)
    monkeypatch.setattr(parity.shutil, "which", lambda name: str(tmp_path / "bin" / name))
    monkeypatch.setattr(parity, "_wait", lambda *_args: None)
    monkeypatch.setattr(parity.secrets, "token_urlsafe", lambda size: marker if engine == "postgresql" else "test-user")
    monkeypatch.setattr(parity.secrets, "token_hex", lambda size: marker if size == 24 else "af" * size)
    monkeypatch.setattr(parity.subprocess, "check_output", lambda *args, **kwargs: "mysqld 8.4.13")
    monkeypatch.setattr(parity.subprocess, "run", initialize)
    monkeypatch.setattr(parity.subprocess, "Popen", launch)
    monkeypatch.setattr(pymysql, "connect", admin)
    server = parity._server(engine, tmp_path, str(tmp_path / "bin" / "mysqld"))
    if fail:
        with pytest.raises(subprocess.CalledProcessError) as error:
            with server:
                pytest.fail("A failed initializer must not launch a server")
        assert marker not in str(error.value)
        assert not launches
    else:
        with server as params:
            if engine == "postgresql":
                assert params["db-password"] == marker
            else:
                assert admin.call_args.kwargs["password"] == marker
            assert not (tmp_path / "init.sql").exists()
            assert not (tmp_path / "init-password").exists()
        assert len(launches) == 1

    _assert_private_bootstrap(engine, calls, launches, marker, tmp_path)


def _assert_private_bootstrap(engine, calls, launches, marker, tmp_path):
    [(command, options)] = calls
    assert options["check"]
    assert Path(command[0]).is_absolute()
    assert Path(command[0]).name == ("initdb" if engine == "postgresql" else "mysqld")
    assert options["stdout"] == options["stderr"] == subprocess.DEVNULL
    if engine == "postgresql":
        assert "--pwfile=/dev/stdin" in command
        assert "scram-sha-256" in command
        assert options["input"] == (marker + "\n").encode()
    else:
        assert "--initialize" in command
        assert "--init-file=/dev/stdin" in command
        assert options["input"] == f"ALTER USER 'root'@'localhost' IDENTIFIED BY '{marker}';\n".encode()
    for argv, kwargs in calls + launches:
        assert marker not in repr(argv)
        assert marker not in repr(kwargs["env"])
    assert all(not arg.startswith("--init-file") for argv, _ in launches for arg in argv)
    assert not (tmp_path / "init.sql").exists()
    assert not (tmp_path / "init-password").exists()
    for path in tmp_path.rglob("*"):
        if path.is_file():
            assert marker.encode() not in path.read_bytes()
