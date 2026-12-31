"""Differential Draw Research checks on disposable SQL databases only.

The server guard and configuration are shared with the existing live SQL
certification. No application database is opened. All hand data is invented.
"""

from __future__ import annotations

import hashlib
import json
from contextlib import closing
from decimal import Decimal
from functools import partial
from pathlib import Path

import pytest

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.research_draw_advantage import DrawRuleProfile, run_draw_advantage_research
from tests.helpers.hh1619_disposable_db import require_hh1619_disposable_backend
from tests.helpers.native_wave2_sql import _import as _import_native
from tests.test_hh1619_draw_research import SYNTHETIC_HAND
from tools.make_demo_db import write_config

_import = partial(_import_native, source_declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE))


def _triple(hand_id: int, *, missing: bool = False) -> str:
    """Independent synthetic triple-draw hand with a real intervening raise."""
    source = SYNTHETIC_HAND.replace("4234567891", str(hand_id)).replace(
        "5 Card Draw Limit", "Triple Draw 2-7 Lowball Limit"
    )
    old = (
        "*** DRAW ***\nPlayer2: stands pat\nPlayer3: discards 1 card\nPlayer1: discards 2 cards\n"
        "Player2: checks\nPlayer3: checks\nPlayer1: checks"
    )
    second_player_draw = "" if missing else "Player3: discards 2 cards\n"
    new = (
        "*** FIRST DRAW ***\nPlayer2: stands pat\nPlayer3: discards 1 card\nPlayer1: discards 2 cards\n"
        "Player2: checks\nPlayer3: checks\nPlayer1: checks\n"
        "*** SECOND DRAW ***\nPlayer2: stands pat\n"
        + second_player_draw
        + "Player1: discards 1 card\nPlayer2: checks\nPlayer3: bets $1.00\n"
        "Player1: raises $1.00 to $2.00\nPlayer2: calls $2.00\nPlayer3: calls $1.00\n"
        "*** THIRD DRAW ***\nPlayer2: discards 2 cards\nPlayer3: discards 1 card\nPlayer1: stands pat\n"
        "Player2: checks\nPlayer3: checks\nPlayer1: checks"
    )
    assert source.count(old) == 1
    source = source.replace(old, new)
    if missing:
        # A first-round PAT followed by an absent second-round observation
        # must remain unknown, not be inferred as a second PAT.
        source = source.replace("Player3: discards 1 card", "Player3: stands pat", 1)
    return source


def _rows(db: Database, sql: str, parameters=()) -> list[tuple]:
    with closing(db.get_cursor()) as cursor:
        cursor.execute(sql, parameters)
        return [tuple(row) for row in cursor.fetchall()]


def _number(value):
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else str(value.normalize())
    return value


def _canonical(value, hand_ids):
    if isinstance(value, dict):
        return {
            key: (
                hand_ids.get(item, item)
                if key == "database_hand_id" and item is not None
                else [hand_ids.get(item[0], item[0]), *(_canonical(v, hand_ids) for v in item[1:])]
                if key == "decision_id" and isinstance(item, (list, tuple)) and item
                else _canonical(item, hand_ids)
            )
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_canonical(item, hand_ids) for item in value]
    return _number(value)


def _sort_rows(rows):
    return sorted(rows, key=lambda row: json.dumps(row, sort_keys=True, default=str))


def _snapshot(config):
    db = Database(config)
    try:
        # Physical IDs may differ across engines. Site hand numbers are the
        # independent fixture identities used to compare every decision.
        hand_ids = {row[0]: str(row[1]) for row in _rows(db, "SELECT id, siteHandNo FROM Hands")}
        actions = _rows(
            db,
            """SELECT h.siteHandNo, g.category, p.name, a.street, a.actionNo,
                   a.actionType, a.numDiscarded, a.amount, a.allIn, a.toCall, a.potBefore
            FROM HandsActions a JOIN Hands h ON h.id=a.handId
            JOIN Gametypes g ON g.id=h.gametypeId JOIN Players p ON p.id=a.playerId
            ORDER BY h.siteHandNo, a.actionNo""",
        )
        players = _rows(
            db,
            """SELECT h.siteHandNo, p.name, hp.seatNo,
                   hp.street1CheckRaiseChanceV2, hp.street2CheckRaiseChanceV2
            FROM HandsPlayers hp JOIN Hands h ON h.id=hp.handId JOIN Players p ON p.id=hp.playerId
            ORDER BY h.siteHandNo, p.name""",
        )
        situations = _rows(
            db,
            """SELECT h.siteHandNo, p.name, s.actionNo, s.street, s.response,
                   s.isAllIn, s.toCall, s.facingAction, s.facingPlayer
            FROM HandsSituations s JOIN Hands h ON h.id=s.handId JOIN Players p ON p.id=s.playerId
            ORDER BY h.siteHandNo, s.actionNo, p.name""",
        )
        # Drivers return BOOLEAN columns as either bool or 0/1. Normalize
        # only declared boolean fields, keeping SQL NULL distinct from false.
        for rows, indices in ((actions, (8,)), (players, (3, 4)), (situations, (5,))):
            for index, row in enumerate(rows):
                values = list(row)
                for column in indices:
                    assert values[column] in (None, False, True, 0, 1)
                    if values[column] is not None:
                        values[column] = int(values[column])
                rows[index] = values

        def profile(_hand):
            return DrawRuleProfile("synthetic-v1", {i: Decimal(1) for i in range(4)}, 4)

        reports = {}
        for label, filters, rules in (
            ("all", {"game": ["27_3draw", "fivedraw"]}, profile),
            ("actor", {"game": ["27_3draw", "fivedraw"], "player": ["Player2"]}, profile),
            ("unknown_rules", {"game": ["27_3draw", "fivedraw"]}, None),
            ("empty", {"game": ["27_3draw"], "player": ["Absent"]}, profile),
        ):
            report = run_draw_advantage_research(
                db, filters, load_hand=lambda hid: hand_factory(hid, config, db), rule_profile_for_hand=rules
            )
            if label == "all":
                # Exercise the supported default loader as well as an explicit
                # individual loader. No batch loader exists on this baseline.
                default_report = run_draw_advantage_research(db, filters, rule_profile_for_hand=rules)
                assert default_report == report
            payload = report.as_dict()
            payload = _canonical(payload, hand_ids)
            for key in (
                "rates",
                "decision_ledger",
                "draw_matrix",
                "transition_ledger",
                "transition_rates",
                "transition_breakdown",
            ):
                if key in payload:
                    payload[key] = _sort_rows(payload[key])
            reports[label] = payload
        return _canonical(
            {"actions": actions, "players": players, "situations": situations, "reports": reports}, hand_ids
        )
    finally:
        db.disconnect()


def _check_fixture(snapshot, hand_count):
    actions = snapshot["actions"]
    assert len({str(row[0]) for row in actions}) == hand_count
    # Explicit fixture expectations, independently of Research classifiers.
    assert any(row[2:7] == ["Player2", 1, 0, "stands pat", 0] for row in actions) or any(
        row[2] == "Player2" and row[3] == 1 and row[5] == "stands pat" for row in actions
    )
    assert snapshot["situations"]
    assert all(
        row[3] in (None, 0, 1, False, True) and row[4] in (None, 0, 1, False, True) for row in snapshot["players"]
    )
    reports = snapshot["reports"]
    assert reports["empty"]["decision_ledger"] == []
    assert {row["player_id"] for row in reports["actor"]["decision_ledger"]} == {"Player2"}
    assert all(row["player_id"] == "Player2" for row in reports["actor"].get("transition_ledger", []))
    unknown_rates = [row for row in reports["unknown_rules"]["rates"] if row["state"] == "unknown"]
    assert unknown_rates
    assert all(row["rate"] is None and row["denominator"] == 0 for row in unknown_rates)
    unknown_ledger = [row for row in reports["unknown_rules"]["decision_ledger"] if row["state"] == "unknown"]
    # The legacy betting ledger uses False outside the eligible population.
    # Its explicit state distinguishes that sentinel from an observed negative.
    assert unknown_ledger and all(row["numerator"] is False for row in unknown_ledger)
    ledger = reports["all"]["transition_ledger"]
    raised = [
        row
        for row in ledger
        if row["kind"] == "break_pat"
        and row["player_id"] == "Player2"
        and row["draw_number"] == 2
        and row["outcome"] == "break"
        and row["pressure_exposures"]
    ]
    assert raised
    assert all(row["next_count"] == 2 for row in raised)
    assert all(
        any(p["kind"] == "raise" and p["aggressor"] == "Player1" for p in row["pressure_exposures"]) for row in raised
    )
    if hand_count > 1:
        assert any(
            row["kind"] == "break_pat"
            and row["player_id"] == "Player3"
            and row["draw_number"] == 1
            and row["outcome"] == "unknown"
            for row in ledger
        )
    rates = reports["all"]["transition_rates"]
    assert any(row["metric"] == "break_pat_vs_raise" and row["numerator"] > 0 for row in rates)


def _config(tmp_path: Path, backend: str, monkeypatch, settings=None):
    tmp_path.mkdir()
    example = Path(__file__).resolve().parents[1] / "HUD_config.xml.example"
    config = Config(file=str(write_config(tmp_path, example)))
    params = config.get_db_parameters()
    if backend == "sqlite":
        params.update(
            {
                "db-server": "sqlite",
                "db-backend": Database.SQLITE,
                "db-databaseName": str(tmp_path / "cert.sqlite3"),
                "db-path": "",
            }
        )
    else:
        # The shared guard has already verified the dedicated scratch database.
        assert settings is not None
        host, database, user, password, port = (
            settings["HOST"],
            settings["DB"],
            settings["USER"],
            settings["PASSWORD"],
            settings["PORT"],
        )
        params.update(
            {
                "db-server": backend,
                "db-backend": Database.PGSQL if backend == "postgresql" else Database.MYSQL_INNODB,
                "db-host": host,
                "db-port": port,
                "db-databaseName": database,
                "db-name": database,
                "db-path": "",
                "db-user": user,
                "db-password": password,
            }
        )
        if backend == "postgresql":
            for key, value in {
                "HOST": host,
                "PORT": str(port),
                "USER": user,
                "PASSWORD": password,
                "DATABASE": database,
            }.items():
                monkeypatch.setenv("PG" + key, value)
    config.get_db_parameters = lambda: params
    import_settings = config.get_import_parameters()
    import_settings.update({"cacheSessions": False, "callFpdbHud": False})
    config.get_import_parameters = lambda: import_settings
    return config


def _check_rollback(db: Database) -> None:
    """An interrupted update must not leak into reconstructed decisions."""
    hand_id, action_no = _rows(db, "SELECT handId, actionNo FROM HandsActions ORDER BY handId, actionNo")[0]
    statement = (
        "UPDATE HandsActions SET amount=amount+1 WHERE handId=? AND actionNo=?"
        if db.sql.query["placeholder"] == "?"
        else "UPDATE HandsActions SET amount=amount+1 WHERE handId=%s AND actionNo=%s"
    )
    with pytest.raises(RuntimeError, match="deliberate rollback"), db.transaction():
        with closing(db.get_cursor()) as cursor:
            cursor.execute(statement, (hand_id, action_no))
            assert cursor.rowcount == 1
        raise RuntimeError("deliberate rollback")


def _check_rebuilds(config, incremental):
    from fpdb_3_legacy.analytics_rebuild import AnalyticsRebuilder, RebuildScope

    db = Database(config)
    try:
        _check_rollback(db)
    finally:
        db.disconnect()
    assert _snapshot(config) == incremental
    db = Database(config)
    try:
        hand_id = _rows(db, "SELECT id FROM Hands ORDER BY siteHandNo")[1][0]
        scoped = AnalyticsRebuilder(db, config).run(["situations"], scope=RebuildScope(hand_ids=[hand_id]))
        assert (scoped.scanned, scoped.rebuilt, scoped.failed, scoped.skipped) == (1, 1, 0, 0), scoped.as_dict()
    finally:
        db.disconnect()
    assert _snapshot(config) == incremental
    db = Database(config)
    try:
        full = AnalyticsRebuilder(db, config).run(["situations"])
        assert (full.scanned, full.rebuilt, full.failed, full.skipped) == (3, 3, 0, 0), full.as_dict()
        db.rebuild_cache(None, None, "HudCache")
    finally:
        db.disconnect()
    rebuilt = _snapshot(config)
    assert rebuilt == incremental
    return rebuilt


def _check_source_edit(config, baseline):
    """A committed action edit must survive an independent reload and restore."""
    db = Database(config)
    try:
        hand_id, action_no, original_type, original_count = _rows(
            db,
            """SELECT a.handId, a.actionNo, a.actionType, a.numDiscarded
            FROM HandsActions a JOIN Hands h ON h.id=a.handId
            WHERE h.siteHandNo=991000000001 AND a.actionNo=6""",
        )[0]
        assert (original_type, original_count) == ("stands pat", 0)
        update = (
            "UPDATE HandsActions SET actionType=?, numDiscarded=? WHERE handId=? AND actionNo=?"
            if db.sql.query["placeholder"] == "?"
            else "UPDATE HandsActions SET actionType=%s, numDiscarded=%s WHERE handId=%s AND actionNo=%s"
        )
        with db.transaction(), closing(db.get_cursor()) as cursor:
            cursor.execute(update, ("discards", 1, hand_id, action_no))
            assert cursor.rowcount == 1
    finally:
        db.disconnect()
    try:
        edited = _snapshot(config)
        changed = [
            (before, after)
            for before, after in zip(baseline["actions"], edited["actions"], strict=True)
            if before != after
        ]
        assert len(changed) == 1
        assert changed[0][0][5:7] == ["stands pat", 0]
        assert changed[0][1][5:7] == ["discards", 1]
        assert edited["reports"]["all"]["decision_ledger"] != baseline["reports"]["all"]["decision_ledger"]
    finally:
        db = Database(config)
        try:
            with db.transaction(), closing(db.get_cursor()) as cursor:
                cursor.execute(update, (original_type, original_count, hand_id, action_no))
                assert cursor.rowcount == 1
        finally:
            db.disconnect()
    assert _snapshot(config) == baseline


def _exercise(tmp_path: Path, backend: str, monkeypatch, settings=None):
    config = _config(tmp_path, backend, monkeypatch, settings)
    db = Database(config)
    try:
        version = _rows(db, "SELECT sqlite_version()" if backend == "sqlite" else "SELECT version()")[0][0]
        if backend != "sqlite":
            # Never mistake MariaDB for Oracle MySQL in hosted CI.
            import os

            if os.environ.get("GITHUB_ACTIONS") == "true" and backend == "mysql":
                assert "MariaDB" not in version and version.startswith("8.4.")
        db.recreate_tables()
    finally:
        db.disconnect()

    first = tmp_path / "synthetic-1.txt"
    first.write_text(_triple(991000000001), encoding="utf-8")
    second = tmp_path / "synthetic-2.txt"
    second.write_text(_triple(991000000002, missing=True), encoding="utf-8")
    third = tmp_path / "synthetic-3.txt"
    third.write_text(SYNTHETIC_HAND.replace("4234567891", "991000000003"), encoding="utf-8")
    assert _import(config, first) == (1, 0)
    initial = _snapshot(config)
    _check_fixture(initial, 1)
    assert _import(config, second) == (1, 0)
    assert _import(config, third) == (1, 0)
    incremental = _snapshot(config)
    _check_fixture(incremental, 3)
    # The streaming adapter borrows a separate read-only worker connection on
    # servers. Compare its complete report with the established direct reader.
    from fpdb_3_legacy.research_draw_stream import open_draw_research

    db = Database(config)
    try:
        filters = {"game": ["27_3draw", "fivedraw"]}
        expected = run_draw_advantage_research(db, filters)
        with open_draw_research(db, filters, batch_size=1) as snapshot:
            assert snapshot.materialize() == expected
    finally:
        db.disconnect()
    assert _import(config, first) == (0, 1)
    assert _snapshot(config) == incremental
    rebuilt = _check_rebuilds(config, incremental)
    _check_source_edit(config, rebuilt)
    digest = hashlib.sha256(json.dumps(rebuilt, sort_keys=True, default=str).encode()).hexdigest()
    print(f"HH1619 SQL {backend} version={version} canonical_sha256={digest}")
    return rebuilt


@pytest.mark.integration
@pytest.mark.parametrize("backend", ["sqlite", "postgresql", "mysql"])
def test_draw_research_disposable_sql_parity(tmp_path, monkeypatch, backend):
    # The reference is a fresh SQLite DB, never the application's database.
    settings = None if backend == "sqlite" else require_hh1619_disposable_backend(backend)
    reference = _exercise(tmp_path / "reference", "sqlite", monkeypatch)
    if backend == "sqlite":
        return
    actual = _exercise(tmp_path / "server", backend, monkeypatch, settings)
    assert actual == reference


def test_exporter_reports_unprovisioned_backends_as_usage_error(tmp_path, monkeypatch, capsys):
    import sys

    from tools.hh1619_sql_export import main

    output = tmp_path / "not-created"
    monkeypatch.delenv("FPDB_HH1619_DISPOSABLE", raising=False)
    monkeypatch.setattr(sys, "argv", ["hh1619_sql_export", "--output", str(output)])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2
    assert "disposable" in capsys.readouterr().err
    assert not output.exists()
