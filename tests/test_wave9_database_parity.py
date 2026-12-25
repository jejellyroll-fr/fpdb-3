"""Persisted decision parity on a disposable SQLite database.

The same workload can be run on newly started local PostgreSQL, MariaDB or
MySQL servers with tools/wave9_database_parity.py. No external DB is used.
"""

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
    import pytest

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
