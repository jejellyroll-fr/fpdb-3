"""Exercise Draw Research on disposable local databases. No existing server is used.

Run with ``python tools/wave9_database_parity.py --engines sqlite postgresql mariadb``.
MySQL requires a separate MySQL 8.4 mysqld and its initialization utility.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import subprocess  # nosec B404
import sys
import tempfile
import time
from collections import Counter
from contextlib import contextmanager
from dataclasses import replace
from decimal import Decimal
from importlib.metadata import version
from pathlib import Path
from typing import Any
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _require(condition: object, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _mysql_identifier(name: str) -> str:
    # Database names are generated locally and restricted to a fixed alphabet.
    if not re.fullmatch(r"w9_[0-9a-f]{16}", name):
        raise ValueError("Invalid generated database name")
    return "`" + name + "`"


def _port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _binary(name: str) -> str:
    binary = shutil.which(name)
    if not binary:
        raise RuntimeError(f"Required local executable not found: {name}")
    return os.path.abspath(binary)


def _server_env(directory: Path) -> dict[str, str]:
    # Child servers receive only the paths and locale needed for this test.
    return {"PATH": os.environ.get("PATH", os.defpath), "HOME": str(directory), "LANG": "C"}


def _wait(process: subprocess.Popen, ready: Any) -> None:
    for _ in range(150):
        if process.poll() is not None:
            raise RuntimeError("Disposable database exited before becoming ready")
        try:
            ready()
            return
        except Exception:
            time.sleep(0.2)
    raise RuntimeError("Disposable database did not become ready")


def _stop(process: subprocess.Popen) -> None:
    # This handle is always the child created by this invocation.
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)


@contextmanager
def _postgres_server(directory: Path):
    import psycopg

    port = _port()
    name = "w9_" + secrets.token_hex(8)
    data = directory / "data"
    password = secrets.token_urlsafe(24)
    env = _server_env(directory)
    process = None
    with (directory / "server.log").open("wb") as log:
        try:
            subprocess.run(  # nosec B603  # nosemgrep
                [
                    _binary("initdb"), "-D", str(data), "-A", "scram-sha-256", "-U", name,
                    "--pwfile=/dev/stdin", "--no-locale", "--encoding=UTF8",
                ],
                input=(password + "\n").encode("ascii"),
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=env,
            )
            process = subprocess.Popen(  # nosec B603  # nosemgrep
                [
                    _binary("postgres"),
                    "-D",
                    str(data),
                    "-c",
                    "listen_addresses=127.0.0.1",
                    "-c",
                    "unix_socket_directories=",
                    "-p",
                    str(port),
                    "-c",
                    "shared_buffers=32MB",
                    "-c",
                    "max_connections=16",
                ],
                stdout=log,
                stderr=log,
                env=env,
            )

            def ready():
                with psycopg.connect(host="127.0.0.1", port=port, user=name, password=password, dbname="postgres"):
                    pass

            _wait(process, ready)
            yield {
                "db-server": "postgresql",
                "db-backend": 3,
                "db-host": "127.0.0.1",
                "db-port": port,
                "db-name": "postgres",
                "db-databaseName": "postgres",
                "db-user": name,
                "db-password": password,
                "db-path": "",
            }
        finally:
            if process is not None:
                _stop(process)


def _mariadb_admin() -> str:
    import pwd

    account = pwd.getpwuid(os.geteuid()).pw_name
    if not re.fullmatch(r"[a-zA-Z0-9_.-]+", account):
        raise ValueError("Unsupported local MariaDB socket account")
    return account


def _initialize_mysql(engine: str, binary: str, data: Path, log) -> dict[str, str]:
    version = subprocess.check_output([binary, "--version"], text=True, env=_server_env(data.parent))  # nosec B603  # nosemgrep
    if engine == "mysql" and ("MariaDB" in version or not re.search(r"\b8\.4\.", version)):
        raise RuntimeError("MySQL engine requires MySQL 8.4, not MariaDB or another version")
    if engine == "mariadb" and "MariaDB" not in version:
        raise RuntimeError("MariaDB engine requires a MariaDB server binary")
    payload = None
    if engine == "mariadb":
        admin = {"user": _mariadb_admin()}
        command = [
            _binary("mariadb-install-db"),
            "--no-defaults",
            f"--datadir={data}",
            "--auth-root-authentication-method=socket",
            f"--auth-root-socket-user={admin['user']}",
            "--skip-test-db",
        ]
    else:
        basedir = Path(binary).resolve().parents[1]
        admin_secret = secrets.token_hex(24)
        admin = {"user": "root", "password": admin_secret}
        payload = f"ALTER USER 'root'@'localhost' IDENTIFIED BY '{admin_secret}';\n".encode("ascii")
        # MySQL prints a temporary root password during initialization.
        log = subprocess.DEVNULL
        private_files = data.parent / "files"
        private_files.mkdir(mode=0o700)
        command = [
            binary,
            "--no-defaults",
            "--initialize",
            "--init-file=/dev/stdin",
            "--skip-log-bin",
            f"--basedir={basedir}",
            f"--datadir={data}",
            f"--secure-file-priv={private_files}",
            "--mysqlx=0",
        ]
    env = _server_env(data.parent)
    subprocess.run(command, input=payload, check=True, stdout=log, stderr=log, env=env)  # nosec B603  # nosemgrep
    return admin


@contextmanager
def _mysql_server(engine: str, directory: Path, mysql_binary: str | None):
    import pymysql

    executable = "mysqld" if engine == "mysql" else "mariadbd"
    candidate = mysql_binary if engine == "mysql" and mysql_binary else executable
    binary = str(Path(_binary(candidate)).resolve())
    if Path(binary).name != executable:
        raise ValueError(f"Expected a local {executable} executable")
    port = _port()
    name = "w9_" + secrets.token_hex(8)
    password = secrets.token_urlsafe(24)
    data = directory / "data"
    sock = directory / "mysql.sock"
    process = None
    with (directory / "server.log").open("wb") as log:
        try:
            admin_options = _initialize_mysql(engine, binary, data, log)
            admin_options["unix_socket"] = str(sock)
            extra = [f"--secure-file-priv={directory / 'files'}"]
            if engine == "mariadb":
                (directory / "files").mkdir(mode=0o700)
            else:
                extra.extend([f"--basedir={Path(binary).resolve().parents[1]}", "--mysqlx=0"])
            command = [
                binary,
                "--no-defaults",
                *extra,
                f"--datadir={data}",
                f"--socket={sock}",
                f"--pid-file={directory / 'mysql.pid'}",
                "--bind-address=127.0.0.1",
                f"--port={port}",
                "--skip-name-resolve",
                "--skip-log-bin",
                "--innodb-buffer-pool-size=64M",
                "--max-connections=16",
            ]
            # The executable is resolved locally and arguments contain only private test paths.
            process = subprocess.Popen(command, stdout=log, stderr=log, env=_server_env(directory))  # nosec B603  # nosemgrep

            def ready():
                conn = pymysql.connect(**admin_options, connect_timeout=1)
                conn.close()

            _wait(process, ready)
            conn = pymysql.connect(**admin_options, autocommit=True)
            try:
                with conn.cursor() as cursor:
                    # The identifier is generated locally and validated by _mysql_identifier.
                    cursor.execute(f"CREATE DATABASE {_mysql_identifier(name)} CHARACTER SET utf8mb4")  # nosemgrep
                    cursor.execute("CREATE USER %s@'127.0.0.1' IDENTIFIED BY %s", (name, password))
                    cursor.execute(f"GRANT ALL ON {_mysql_identifier(name)}.* TO %s@'127.0.0.1'", (name,))  # nosemgrep
            finally:
                conn.close()
            yield {
                "db-server": "mysql",
                "db-backend": 2,
                "db-host": "127.0.0.1",
                "db-port": port,
                "db-name": name,
                "db-databaseName": name,
                "db-user": name,
                "db-password": password,
                "db-path": "",
            }
        finally:
            if process is not None:
                _stop(process)


@contextmanager
def _server(engine: str, directory: Path, mysql_binary: str | None = None):
    """Start a new server under a private directory, yielding only its own config."""
    if engine == "sqlite":
        yield {
            "db-server": "sqlite",
            "db-backend": 4,
            "db-databaseName": str(directory / "test.sqlite3"),
            "db-name": str(directory / "test.sqlite3"),
            "db-host": "localhost",
            "db-port": 5432,
            "db-user": "test",
            "db-password": secrets.token_urlsafe(16),
            "db-path": "",
        }
    elif engine == "postgresql":
        with _postgres_server(directory) as params:
            yield params
    else:
        with _mysql_server(engine, directory, mysql_binary) as params:
            yield params


def _copy_fixture(source: Path, destination: Path, number: int) -> None:
    contents, changed = re.subn(r"(?<=#)\d+", str(number), source.read_text(encoding="utf-8"), count=1)
    _require(changed == 1, "Parity check failed: changed == 1")
    destination.write_text(contents, encoding="utf-8")


def _batch_loader(db: Any):
    from fpdb_3_legacy.research_draw_batch import BatchHandLoader

    cursor = db.get_cursor()
    cursor.execute("SELECT id FROM Hands ORDER BY id")
    return BatchHandLoader(db, tuple(int(row[0]) for row in cursor.fetchall()))


def _snapshot(db: Any) -> dict:
    from fpdb_3_legacy.research_draw_advantage import DrawRuleProfile, run_draw_advantage_research

    def profile(_hand):
        return DrawRuleProfile("wave9-synthetic-cap-v1", {0: Decimal("1"), 1: Decimal("1")}, 4)

    report = run_draw_advantage_research(db, {}, rule_profile_for_hand=profile, load_hand=_batch_loader(db))
    return {
        "rates": [rate.as_dict() for rate in report.rates],
        "ledger": list(report.decision_ledger),
        "matrix": list(report.draw_matrix),
        "coverage": dict(report.coverage),
    }


def _check_batch(db: Any) -> dict[str, int]:
    """Compare batched and individual loading, counting actual SELECTs."""
    from fpdb_3_legacy.Hand import hand_factory
    from fpdb_3_legacy.research_draw_advantage import DrawRuleProfile, run_draw_advantage_research
    from fpdb_3_legacy.research_draw_batch import _BatchDatabase

    def profile(_hand):
        return DrawRuleProfile("wave9-synthetic-cap-v1", {0: Decimal("1"), 1: Decimal("1")}, 4)

    original_cursor, original_read = db.get_cursor, _BatchDatabase._read
    counts = {"batch_selects": 0, "individual_selects": 0, "batch_queries": 0, "batch_failures": 0}
    mode = "batch_selects"

    class CountingCursor:
        def __init__(self, cursor):
            self.cursor = cursor

        def __getattr__(self, name):
            return getattr(self.cursor, name)

        def execute(self, sql, *args, **kwargs):
            if sql.lstrip().casefold().startswith("select"):
                counts[mode] += 1
            return self.cursor.execute(sql, *args, **kwargs)

    def read(owner, key):
        counts["batch_queries"] += 1
        try:
            return original_read(owner, key)
        except Exception:
            counts["batch_failures"] += 1
            raise

    with patch.object(db, "get_cursor", lambda **kwargs: CountingCursor(original_cursor(**kwargs))):
        with patch.object(_BatchDatabase, "_read", read):
            batch = run_draw_advantage_research(db, {}, rule_profile_for_hand=profile, load_hand=_batch_loader(db))
        mode = "individual_selects"
        individual = run_draw_advantage_research(
            db, {}, load_hand=lambda hand_id: hand_factory(hand_id, db.config, db), rule_profile_for_hand=profile
        )
    _require(batch == individual, "Parity check failed: batch == individual")
    _require(
        counts["batch_queries"] > 0 and counts["batch_failures"] == 0,
        "Parity check failed: counts['batch_queries'] > 0 and counts['batch_failures'] == 0",
    )
    _require(
        0 < counts["batch_selects"] < counts["individual_selects"],
        "Parity check failed: 0 < counts['batch_selects'] < counts['individual_selects']",
    )
    return counts


def _check_postgresql_recovery(db: Any) -> None:
    """An invalid optional batch query must leave the transaction usable."""
    if db.backend != 3:
        return
    from fpdb_3_legacy.research_draw_batch import _BatchDatabase

    original_query = _BatchDatabase._query
    failures = []

    def broken_query(owner, key):
        if key == "get_gameinfo_from_hid":
            failures.append(key)
            return "SELECT nonexistent_wave9_column"
        return original_query(owner, key)

    expected = _snapshot(db)
    cursor = db.get_cursor()
    cursor.execute("CREATE TEMP TABLE wave9_sentinel (value INTEGER) ON COMMIT DROP")
    cursor.execute("INSERT INTO wave9_sentinel VALUES (73)")
    with patch.object(_BatchDatabase, "_query", broken_query):
        _require(_snapshot(db) == expected, "Parity check failed: _snapshot(db) == expected")
    _require(failures, "Parity check failed: failures")
    cursor = db.get_cursor()
    cursor.execute("SELECT value FROM wave9_sentinel")
    _require(cursor.fetchone()[0] == 73, "Batch failure lost earlier transaction state")
    _check_postgresql_optional_recovery(db)
    cursor.execute("SELECT value FROM wave9_sentinel")
    _require(cursor.fetchone()[0] == 73, "Optional read lost earlier transaction state")


def _check_postgresql_optional_recovery(db: Any) -> None:
    from fpdb_3_legacy.research_batch_sql import _READS
    from fpdb_3_legacy.research_draw_batch import _BatchDatabase

    # Exercise the actual high-level readers, including the splash handler.
    ids = _batch_loader(db).ids
    for key in ("get_hands_showdown", "get_hands_cashout", "get_hands_splash"):
        missing = db.sql.query[key].replace("p.name", "p.nonexistent_wave9_column")
        batch_missing = _READS[key].replace("p.name", "p.nonexistent_wave9_column")
        with patch.dict(db.sql.query, {key: missing}), patch.dict(_READS, {key: batch_missing}):
            batch = _BatchDatabase(db, ids)
            result = getattr(batch, key)(ids[0])
            _require(isinstance(result, dict) and not result, f"Expected an empty optional result for {key}")
            _require(batch.disabled == {key}, f"Expected failed batch and fallback for {key}")
        cursor = db.get_cursor()
        cursor.execute("SELECT value FROM wave9_sentinel")
        _require(cursor.fetchone()[0] == 73, f"Transaction lost after {key}")


def _check_filtered_drilldown(db: Any) -> None:
    """Reconcile a player filter and its ledger with persisted action identities."""
    from fpdb_3_legacy.Hand import hand_factory
    from fpdb_3_legacy.research_draw_advantage import DrawRuleProfile, run_draw_advantage_research

    def profile(_hand):
        return DrawRuleProfile("wave9-synthetic-cap-v1", {0: Decimal("1"), 1: Decimal("1")}, 4)

    whole = _snapshot(db)["ledger"]
    player = whole[0]["player_id"]
    filtered = run_draw_advantage_research(
        db, {"player": [player]}, rule_profile_for_hand=profile, load_hand=_batch_loader(db)
    )
    individual = run_draw_advantage_research(
        db,
        {"player": [player]},
        rule_profile_for_hand=profile,
        load_hand=lambda hand_id: hand_factory(hand_id, db.config, db),
    )
    _require(filtered == individual, "Parity check failed: filtered == individual")
    _require(
        list(filtered.decision_ledger) == [row for row in whole if row["player_id"] == player],
        "Parity check failed: list(filtered.decision_ledger) == [row for row in whole if row['player_id'] == player]",
    )
    _require(filtered.decision_ledger, "Parity check failed: filtered.decision_ledger")
    cursor = db.get_cursor()
    cursor.execute(
        "SELECT a.handId, a.actionNo, a.streetActionNo, a.street, p.name "
        "FROM HandsActions a JOIN Players p ON p.id = a.playerId ORDER BY a.handId, a.actionNo"
    )
    actions = {}
    for hand_id, action_no, street_action_no, street, name in cursor.fetchall():
        key = (int(hand_id), int(action_no))
        _require(
            key not in actions and street_action_no is not None,
            "Parity check failed: key not in actions and street_action_no is not None",
        )
        actions[key] = (name, street)
    for row in filtered.decision_ledger:
        _require(
            actions[(row["database_hand_id"], row["action_no"])] == (row["player_id"], row["street"]),
            "Parity check failed: actions[row['database_hand_id'], row['action_no']] == (row['player_id'], row['street'])",
        )


def _check_scalar_types(db: Any) -> None:
    """Check nullable booleans and fixed-point values across DB drivers."""
    cursor = db.get_cursor()
    cursor.execute("CREATE TEMPORARY TABLE wave9_scalar_probe (id INTEGER, flag BOOLEAN, amount DECIMAL(12,4))")
    marker = db.sql.query["placeholder"]
    try:
        for row in ((1, True, "0.1234"), (2, False, "12.5000"), (3, None, None)):
            if marker == "?":
                cursor.execute("INSERT INTO wave9_scalar_probe VALUES (?, ?, ?)", row)
            elif marker == "%s":
                cursor.execute("INSERT INTO wave9_scalar_probe VALUES (%s, %s, %s)", row)
            else:
                raise ValueError("Unexpected database placeholder")
        cursor.execute("SELECT id, flag, amount FROM wave9_scalar_probe ORDER BY id")
        rows = cursor.fetchall()
        _require(
            [
                (int(i), None if flag is None else bool(flag), None if value is None else Decimal(str(value)))
                for i, flag, value in rows
            ]
            == [(1, True, Decimal("0.1234")), (2, False, Decimal("12.5")), (3, None, None)],
            "Parity check failed: [(int(i), None if flag is None else bool(flag), None if value is None else Decimal(str(value))) for",
        )
    finally:
        cursor.execute("DROP TABLE wave9_scalar_probe")
        db.commit()


def _trace_report(db, ids, mode):
    """Count driver calls, including Hand reads that use connection.cursor directly."""
    from fpdb_3_legacy.Hand import hand_factory
    from fpdb_3_legacy.research_draw_advantage import run_draw_advantage_research
    from fpdb_3_legacy.research_draw_batch import BatchHandLoader, _BatchDatabase

    def individual(hid):
        return hand_factory(hid, db.config, db)

    loader = {"individual": individual, "batch": BatchHandLoader(db, ids), "automatic": None}[mode]
    connection = db.connection
    commands = Counter()
    reads = Counter()
    original_read = _BatchDatabase._read

    class Cursor:
        def __init__(self, source):
            self.source = source

        def __getattr__(self, name):
            return getattr(self.source, name)

        def execute(self, sql, *args, **kwargs):
            commands[sql.lstrip().split(None, 1)[0].upper()] += 1
            return self.source.execute(sql, *args, **kwargs)

    class Connection:
        def __getattr__(self, name):
            return getattr(connection, name)

        def cursor(self, *args, **kwargs):
            return Cursor(connection.cursor(*args, **kwargs))

    def read(owner, key):
        result = original_read(owner, key)
        reads[key] += 1
        return result

    db._gameinfo_cache.clear()
    with patch.object(db, "connection", Connection()), patch.object(_BatchDatabase, "_read", read):
        report = run_draw_advantage_research(db, {"game": ["27_3draw"]}, load_hand=loader)
    size = len(ids)
    lots = (size + 127) // 128 if mode == "batch" or (mode == "automatic" and size >= 40) else 0
    print(f"hands={size} mode={mode} commands={dict(commands)} batch_reads={sum(reads.values())}")
    _require(report.coverage["loaded_hands"] == size, "Incomplete decision population")
    _require(len(reads) == (8 if lots else 0) and all(n == lots for n in reads.values()), "Missing batch reads")
    _require(commands["SELECT"] == 1 + 8 * (lots or size), "Unexpected fallback or SELECT count")
    return report


def _compare_loaders(db, ids):
    reference = _trace_report(db, ids, "individual")
    for mode in ("batch", "automatic"):
        _require(_trace_report(db, ids, mode) == reference, f"{mode} differs from individual loading")
    return reference


def _change_one_action(db, row_id, value):
    cursor = db.get_cursor()
    if db.backend == 4:
        cursor.execute("UPDATE HandsActions SET streetActionNo = ? WHERE id = ?", (value, row_id))
    else:
        cursor.execute("UPDATE HandsActions SET streetActionNo = %s WHERE id = %s", (value, row_id))
    _require(cursor.rowcount == 1, "Expected exactly one changed action")
    db.commit()


def _verify_last_lot(db, ids, reference):
    # The fixture has multiple decisions per hand. Change one in the partial lot.
    target = reference.decision_ledger[-1]
    hid, action = target["database_hand_id"], target["action_no"]
    _require(hid == ids[-1], "Expected the final hand in the partial lot")
    cursor = db.get_cursor()
    cursor.execute("SELECT id, handId, actionNo, streetActionNo FROM HandsActions")
    [(row_id, value)] = [(i, s) for i, h, a, s in cursor.fetchall() if h == hid and a == action]
    _change_one_action(db, row_id, value + 10)
    try:
        changed = _compare_loaders(db, ids)
        rejected = changed.coverage["unreconciled_decisions"]
        target_key = (hid, target["player_id"], action)
        _require(
            [(r["database_hand_id"], r["player_id"], r["action_no"]) for r in rejected] == [target_key],
            "Expected only the edited decision to be rejected",
        )
        other = [
            r for r in reference.decision_ledger
            if (r["database_hand_id"], r["player_id"], r["action_no"]) != target_key
        ]
        _require(list(changed.decision_ledger) == other, "Another decision changed")
    finally:
        _change_one_action(db, row_id, value)
    _require(_compare_loaders(db, ids) == reference, "Restoration failed")
    return _digest(changed.as_dict())


def _digest(report):
    return hashlib.sha256(json.dumps(report, sort_keys=True, default=str).encode()).hexdigest()


def _check_boundaries(db, importer, directory):
    # The two-hand fixture already contains one 2-7 hand, imported second.
    source = (ROOT / "tests/fixtures/hands/pokerstars/draw/triple_draw.txt").read_text(encoding="utf-8")
    previous = 1
    results = {}
    for size in (39, 40, 127, 128, 129):
        path = directory / f"increment-{size}.txt"
        hands = [source.replace("35839001292", str(98_000_000_000 + i), 1) for i in range(previous, size)]
        path.write_text("\n\n".join(hands), encoding="utf-8")
        importer.addImportFile(str(path), "PokerStars")
        _require(importer.runImport()[0] == size - previous, "Incomplete incremental import")
        ids = _batch_loader(db).ids[1:]
        _require(len(ids) == size, "Incorrect hand count")
        report = _compare_loaders(db, ids)
        _require(not report.coverage["exclusions"] and report.decision_ledger, "Unexpected exclusions")
        results[str(size)] = _digest(report.as_dict())
        if size == 129:
            results["edited"] = _verify_last_lot(db, ids, report)
        previous = size
    print(f"Boundary digests: {results}")
    return results


def _print_versions(db):
    cursor = db.get_cursor()
    cursor.execute("SELECT sqlite_version()" if db.backend == 4 else "SELECT version()")
    driver = {2: "pymysql", 3: "psycopg", 4: "sqlite3"}[db.backend]
    driver_version = sys.version.split()[0] if driver == "sqlite3" else version(driver)
    print(f"Server={cursor.fetchone()[0]} driver={driver} {driver_version}")


def _check_stream_parity(db: Any) -> str:
    """Compare persisted complete and paged reports, including filtered details."""
    from fpdb_3_legacy.research_draw_advantage import DrawRuleProfile, run_draw_advantage_research
    from fpdb_3_legacy.research_draw_stream import open_draw_research

    def profile(_hand):
        return DrawRuleProfile("wave9-synthetic-cap-v1", {0: Decimal("1"), 1: Decimal("1")}, 4)

    reports = []
    for filters in ({}, {"player": ["Player2"]}, {"game": ["27_3draw"]}, {"player": ["absent"]}):
        for rules in (profile, lambda _hand: None):
            expected = run_draw_advantage_research(db, filters, rule_profile_for_hand=rules)
            reports.append(expected.as_dict())
            for size in (1, 2):
                with open_draw_research(db, filters, batch_size=size, rule_profile_for_hand=rules) as snapshot:
                    _require(snapshot.materialize() == expected, "Streamed report differs from persisted reference")
                    for kind, rows in (("decisions", expected.decision_ledger),
                                       ("transitions", expected.transition_ledger),
                                       ("transition_details", expected.transition_details)):
                        _require(tuple(snapshot.iter_details(kind, 1)) == rows, f"Incorrect {kind} page ordering")
                    selection = {"metric": "fold_vs_pat", "numerator": True}
                    _require(
                        list(snapshot.iter_details("decisions", 1, selection=selection))
                        == [row for row in expected.decision_ledger
                            if row["metric"] == "fold_vs_pat" and row["numerator"] is True],
                        "Filtered decision pages differ from persisted reference",
                    )
    return _digest(reports)


def _check_stream_fallback(db: Any) -> None:
    """Force an actual SQL failure and verify the individual fallback remains usable."""
    from fpdb_3_legacy.Hand import hand_factory
    from fpdb_3_legacy.research_draw_advantage import run_draw_advantage_research
    from fpdb_3_legacy.research_draw_batch import BatchHandLoader, _BatchDatabase

    ids = _batch_loader(db).ids
    expected = run_draw_advantage_research(db, {}, load_hand=lambda hid: hand_factory(hid, db.config, db))
    loader = BatchHandLoader(db, ids)
    original = _BatchDatabase._query
    failures = []

    def broken(owner, key):
        if key == "get_gameinfo_from_hid":
            failures.append(key)
            markers = ",".join([owner.sql.query["placeholder"]] * len(owner.ordered_ids))
            return f"SELECT nonexistent_wave9_column WHERE 1 IN ({markers})"  # nosec B608
        return original(owner, key)

    with patch.object(_BatchDatabase, "_query", broken):
        actual = run_draw_advantage_research(db, {}, load_hand=loader)
    _require(failures and loader.batch and "get_gameinfo_from_hid" in loader.batch.disabled, "Fallback not exercised")
    coverage = dict(actual.coverage)
    _require(bool(coverage.pop("batch_read_fallbacks", [])), "Fallback diagnostics missing")
    _require(replace(actual, coverage=coverage) == expected, "Individual fallback differs from reference")
    cursor = db.get_cursor()
    try:
        cursor.execute("SELECT 1")
        _require(cursor.fetchone()[0] == 1, "Transaction unusable after fallback")
    finally:
        cursor.close()


def _check_stream_edit(db: Any) -> None:
    """A committed change to an action identity must invalidate the same decision."""
    baseline = _snapshot(db)
    target = baseline["ledger"][-1]
    cursor = db.get_cursor()
    try:
        cursor.execute("SELECT id, handId, actionNo, streetActionNo FROM HandsActions")
        [(row_id, value)] = [
            (i, s) for i, h, a, s in cursor.fetchall()
            if h == target["database_hand_id"] and a == target["action_no"]
        ]
    finally:
        cursor.close()
    _change_one_action(db, row_id, value + 10)
    try:
        changed = _snapshot(db)
        _require(changed["ledger"] != baseline["ledger"], "Action edit did not change the ledger")
        _check_stream_parity(db)
    finally:
        _change_one_action(db, row_id, value)
    _require(_snapshot(db) == baseline, "Action restoration did not recover the reference")
    _check_stream_parity(db)


def _initialize_workload_schema(db):
    db.recreate_tables()
    _print_versions(db)
    # Exercise the additive migration on an older schema before importing.
    cursor = db.get_cursor()
    try:
        cursor.execute("ALTER TABLE Hands DROP COLUMN layeredAntes")
    finally:
        cursor.close()
    db.commit()
    db.ensure_hands_columns()
    db.ensure_hands_columns()
    _require("layeredantes" in {column.lower() for column in db._get_table_columns("Hands")},
             "The layeredAntes migration did not restore the column")
    _check_scalar_types(db)


def _reconnect_after_situations_rebuild(db, cfg):
    from fpdb_3_legacy.analytics_rebuild import AnalyticsRebuilder
    from fpdb_3_legacy.Database import Database

    result = AnalyticsRebuilder(db, cfg).run(["situations"])
    _require(result.failed == 0 and result.rebuilt == 2, "Incomplete situations rebuild")
    db.commit()
    db.disconnect()
    return Database(cfg)


def _native_stars_declaration():
    from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind

    return SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)


def _reimport_fixtures(importer, files, directory):
    for file in files:
        copy = directory / ("repeat-" + file.name)
        shutil.copyfile(file, copy)
        importer.addImportFile(str(copy), "PokerStars", source_declaration=_native_stars_declaration())
    _require(importer.runImport()[:5] == (0, 2, 0, 0, 0), "Expected two duplicate hands")


def run_workload(params: dict, directory: Path, *, boundaries: bool = False, stream_parity: bool = False) -> dict:
    """Import, filter, reimport and rebuild using the provided disposable configuration."""
    from fpdb_3_legacy.Configuration import Config
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.Importer import Importer

    config_path = directory / "HUD_config.xml"
    shutil.copyfile(ROOT / "HUD_config.xml.example", config_path)
    cfg = Config(file=str(config_path))
    setattr(cfg, "get_db_parameters", lambda: params)
    db = Database(cfg)
    try:
        _initialize_workload_schema(db)
        importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=cfg, sql=None)
        importer.database.disconnect()
        importer.database = db
        files = [directory / "five.txt", directory / "triple.txt"]
        for source, target, number in zip(
            (
                ROOT / "tests/fixtures/hands/pokerstars/draw/5card_draw.txt",
                ROOT / "tests/fixtures/hands/pokerstars/draw/triple_draw.txt",
            ),
            files,
            (9700000101, 9700000102),
            strict=True,
        ):
            _copy_fixture(source, target, number)
        importer.addImportFile(str(files[0]), "PokerStars", source_declaration=_native_stars_declaration())
        _require(importer.runImport()[0] == 1, "Parity check failed: importer.runImport()[0] == 1")
        first = _snapshot(db)
        if stream_parity:
            first_stream = _check_stream_parity(db)
        importer.addImportFile(str(files[1]), "PokerStars", source_declaration=_native_stars_declaration())
        _require(importer.runImport()[0] > 0, "Parity check failed: importer.runImport()[0] > 0")
        incremental = _snapshot(db)
        if stream_parity:
            incremental_stream = _check_stream_parity(db)
        _require(
            len(incremental["ledger"]) > len(first["ledger"]) > 0,
            "Parity check failed: len(incremental['ledger']) > len(first['ledger']) > 0",
        )
        measurements = _check_batch(db)
        print(f"Batch checks: {measurements}")
        _check_filtered_drilldown(db)
        _check_postgresql_recovery(db)
        # A second path forces the parser to read the whole file again.
        _reimport_fixtures(importer, files, directory)
        _require(_snapshot(db) == incremental, "Parity check failed: _snapshot(db) == incremental")
        if stream_parity:
            _require(_check_stream_parity(db) == incremental_stream, "Duplicate import changed stream reports")
        db.rebuild_cache(None, None, "HudCache")
        _require(_snapshot(db) == incremental, "Parity check failed: _snapshot(db) == incremental")
        if stream_parity:
            db = _reconnect_after_situations_rebuild(db, cfg)
            importer.database = db
            _require(_snapshot(db) == incremental, "Reconnected rebuild differs from import")
            _require(_check_stream_parity(db) == incremental_stream, "Rebuild changed stream reports")
            _check_stream_fallback(db)
            _check_stream_edit(db)
            incremental["stream_digests"] = {"initial": first_stream, "incremental": incremental_stream}
        if boundaries:
            incremental["boundaries"] = _check_boundaries(db, importer, directory)
        return incremental
    finally:
        db.disconnect()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--engines", nargs="+", choices=("sqlite", "postgresql", "mariadb", "mysql"), default=["sqlite"]
    )
    parser.add_argument("--boundaries", action="store_true", help="Compare three loaders across 39 to 129 hands")
    parser.add_argument("--stream-parity", action="store_true", help="Compare paged reports at each persistence stage")
    parser.add_argument("--mysql-binary", help="Local MySQL 8.4 mysqld executable")
    args = parser.parse_args()
    reference = None
    for engine in args.engines:
        with tempfile.TemporaryDirectory(prefix="w9db-") as temp:
            directory = Path(temp)
            with _server(engine, directory, args.mysql_binary) as params:
                snapshot = run_workload(params, directory, boundaries=args.boundaries, stream_parity=args.stream_parity)
        if reference is None:
            reference = snapshot
        else:
            _require(snapshot == reference, "Parity check failed: snapshot == reference")
        digest = hashlib.sha256(json.dumps(snapshot, sort_keys=True, default=str).encode()).hexdigest()
        print(f"{engine}: PASS {digest} ({len(snapshot['ledger'])} ledger rows)")


if __name__ == "__main__":
    main()
