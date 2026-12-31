"""Native synthetic histories for the two PLO4 check-through river lines.

The server cases are opt-in and accept only the disposable loopback databases
created by the Wave 2 harness. Never point them at an application database.
"""

from __future__ import annotations

import hmac
import os
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import pytest

from fpdb_3_legacy import plo_checkthrough_research as study
from fpdb_3_legacy.analytics_query import CompiledQuery, Query, run_hand_ids
from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.plo_checkthrough_research import (
    _events,
    _responses,
    classify_bet,
    grouped_summary,
    measure_checkthrough,
)
from fpdb_3_legacy.research_export import build_checkthrough_export, canonical_json
from fpdb_3_legacy.research_studies import builtin_studies
from tests import test_wave2_plo_semantics as semantics
from tools.make_demo_db import write_config

synthetic_db = semantics.synthetic_db

ROOT = Path(__file__).resolve().parents[1]
COUNTS = {
    "U": {"T1": (80, 15, 5), "T2": (320, 60, 20)},
    "H": {"T1": (40, 45, 15), "T2": (360, 30, 10)},
}
RESPONSES = ("folds", "calls", "raises")
_PARITY_REFERENCE: dict[str, str] = {}


def _native_hand(number: int, population: str, texture: str, line: str, response: str) -> str:
    """Write a legal synthetic PokerStars hand without using the importer as oracle."""
    river = "Kh" if texture == "T1" else "Qd"
    date = "01" if population == "U" else "02"
    bettor, responder = ("Cara", "Erin") if line == "R1" else ("Erin", "Cara")
    actions = ["Erin: checks"] if line == "R1" else []
    actions.append(f"{bettor}: bets $7.50")
    response_text = {"folds": "folds", "calls": "calls $7.50", "raises": "raises $7.50 to $15.00"}[response]
    actions.append(f"{responder}: {response_text}")
    if response == "folds":
        actions.append(f"Uncalled bet ($7.50) returned to {bettor}")
    elif response == "raises":
        actions.append(f"{bettor}: calls $7.50")
    pot = {"folds": "7.50", "calls": "22.50", "raises": "37.50"}[response]
    return "\n".join(
        [
            f"PokerStars Hand #{8900000000 + number}:  Omaha Pot Limit ($0.50/$1.00 USD) - 2026/01/{date} 12:00:00 ET",
            f"Table 'WAVE2 {number}' 6-max Seat #3 is the button",
            "Seat 1: Anna ($100.00 in chips)",
            "Seat 2: Boris ($100.00 in chips)",
            "Seat 3: Cara ($100.00 in chips)",
            "Seat 4: Dave ($100.00 in chips)",
            "Seat 5: Erin ($100.00 in chips)",
            "Seat 6: Frank ($100.00 in chips)",
            "Dave: posts small blind $0.50",
            "Erin: posts big blind $1.00",
            "*** HOLE CARDS ***",
            "Dealt to Cara [Ad Ks 9h 7c]",
            "Frank: folds",
            "Anna: folds",
            "Boris: folds",
            "Cara: raises $2.50 to $3.50",
            "Dave: folds",
            "Erin: calls $2.50",
            "*** FLOP *** [Kd 8d 4c]",
            "Erin: checks",
            "Cara: checks",
            "*** TURN *** [Kd 8d 4c] [2h]",
            "Erin: checks",
            "Cara: checks",
            f"*** RIVER *** [Kd 8d 4c 2h] [{river}]",
            *actions,
            "*** SUMMARY ***",
            f"Total pot ${pot} | Rake $0.00",
            f"Board [Kd 8d 4c 2h {river}]",
            "Seat 3: Cara (button)",
            "Seat 5: Erin (big blind)",
            "",
        ]
    )


def _config(directory: Path, backend: str):
    # Refuse all server targets except the harness's explicitly enabled,
    # private loopback instance. This fixture recreates tables.
    config = Config(file=str(write_config(directory, ROOT / "HUD_config.xml.example")))
    params = config.get_db_parameters()
    if backend == "sqlite":
        params.update(
            {
                "db-server": "sqlite",
                "db-backend": Database.SQLITE,
                "db-databaseName": str(directory / "wave2.sqlite3"),
                "db-path": "",
            }
        )
    else:
        if os.environ.get("WAVE2_PRIVATE_SQL") != "1":
            pytest.skip("requires Wave 2 disposable SQL harness")
        _verify_private_sql(backend)
        prefix = "WAVE2_PG" if backend == "postgresql" else "WAVE2_MYSQL"
        port = int(os.environ[f"{prefix}_PORT"])
        if not 1024 < port < 65536:
            pytest.fail("invalid private SQL port")
        params.update(
            {
                "db-server": backend,
                "db-backend": Database.PGSQL if backend == "postgresql" else Database.MYSQL_INNODB,
                "db-host": "127.0.0.1",
                "db-port": port,
                "db-user": "wave2",
                "db-password": "wave2",
                "db-databaseName": "fpdb_cert",
                "db-name": "fpdb_cert",
                "db-path": "",
            }
        )
    config.get_db_parameters = lambda: params
    settings = config.get_import_parameters()
    settings.update({"cacheSessions": False, "callFpdbHud": False})
    config.get_import_parameters = lambda: settings
    return config


def _verify_private_sql(backend: str) -> None:
    """Verify server storage belongs to this harness before recreating tables."""
    root = Path(os.environ.get("WAVE2_PRIVATE_SQL_ROOT", "/nonexistent")).resolve()
    token = os.environ.get("WAVE2_PRIVATE_SQL_TOKEN", "")
    marker = root / ".wave2-private-sql"
    if not (
        root.name.startswith("sql-")
        and root.parent.name == "07-databases"
        and marker.is_file()
        and token
        and hmac.compare_digest(marker.read_text(encoding="utf-8"), token)
    ):
        pytest.fail("missing or invalid private SQL harness marker")
    prefix = "WAVE2_PG" if backend == "postgresql" else "WAVE2_MYSQL"
    port = int(os.environ[f"{prefix}_PORT"])
    if not 1024 < port < 65536:
        pytest.fail("invalid private SQL port")
    if backend == "postgresql":
        import psycopg

        with psycopg.connect(
            host="127.0.0.1", port=port, dbname="fpdb_cert", user="wave2", password="wave2"
        ) as connection:
            with connection.cursor() as cursor:
                cursor.execute("SHOW data_directory")
                actual = cursor.fetchone()[0]
        expected = root / "pgdata"
    else:
        import pymysql

        connection = pymysql.connect(host="127.0.0.1", port=port, database="fpdb_cert", user="wave2", password="wave2")
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT @@datadir")
                actual = cursor.fetchone()[0]
        finally:
            connection.close()
        expected = root / "mydata"
    if Path(actual).resolve() != expected.resolve():
        pytest.fail("SQL server is not using the harness-owned data directory")


@pytest.mark.parametrize("backend", ["postgresql", "mysql"])
def test_private_sql_guard_accepts_only_harness_storage(backend):
    if os.environ.get("WAVE2_PRIVATE_SQL") != "1":
        pytest.skip("requires Wave 2 disposable SQL harness")
    _verify_private_sql(backend)


def test_private_sql_guard_rejects_missing_marker(tmp_path, monkeypatch):
    root = tmp_path / "07-databases" / "sql-untrusted"
    root.mkdir(parents=True)
    monkeypatch.setenv("WAVE2_PRIVATE_SQL_ROOT", str(root))
    monkeypatch.setenv("WAVE2_PRIVATE_SQL_TOKEN", "untrusted")
    with pytest.raises(pytest.fail.Exception, match="marker"):
        _verify_private_sql("postgresql")


@pytest.fixture(scope="module", params=["sqlite", "postgresql", "mysql"])
def corpus(request, tmp_path_factory):
    directory = tmp_path_factory.mktemp("wave2-" + request.param)
    config = _config(directory, request.param)
    db = Database(config)
    db.recreate_tables()
    expected = {}
    path = directory / "synthetic-hands.txt"
    with path.open("w", encoding="utf-8") as out:
        number = 0
        for population, textures in COUNTS.items():
            for line in ("R1", "R2"):
                for texture, counts in textures.items():
                    for response, count in zip(RESPONSES, counts, strict=True):
                        for _ in range(count):
                            number += 1
                            expected[str(8900000000 + number)] = (population, line, texture, response)
                            out.write(_native_hand(number, population, texture, line, response) + "\n")
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.setCallHud(False)
    importer.set_progress_callbacks(lambda _total: None, lambda _path, _count: None, lambda: None)
    importer.database = db
    importer.addImportFile(str(path), "PokerStars", source_declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE))
    try:
        result = importer.runImport()
        assert result[4] == 0, result
        assert result[0] == len(expected), result
        yield db, expected
    finally:
        db.disconnect()


def test_native_histories_reconcile_exact_keys_and_populations(corpus):
    db, expected = corpus
    cursor = db.get_cursor()
    cursor.execute("SELECT id, siteHandNo FROM Hands")
    hand_ids = {int(hand): str(site_hand) for hand, site_hand in cursor.fetchall()}
    assert set(hand_ids.values()) == set(expected)
    observed_keys = set()
    textures_by_label = {}
    for line, prefix, actor in (
        ("R1", "srp_btn_checks_through_bb_checked", "BTN"),
        ("R2", "srp_btn_checks_through", "BB"),
    ):
        events = _events(db, prefix, "river", actor, "bets")
        responses = _responses(db, events)
        assert len(events) == 1000
        observed = Counter()
        for event in events:
            key = (event.hand, event.action_no)
            assert key not in observed_keys
            observed_keys.add(key)
            population, expected_line, texture, response = expected[hand_ids[event.hand]]
            assert expected_line == line
            assert classify_bet(event.bet()) == "pot"
            assert responses[(event.hand, event.action_no + 1)][1] == response
            assert event.texture is not None
            textures_by_label.setdefault(texture, set()).add(event.texture)
            observed[(population, texture, response)] += 1
        for population, textures in COUNTS.items():
            for texture, counts in textures.items():
                assert tuple(observed[(population, texture, response)] for response in RESPONSES) == counts
    assert len(observed_keys) == len(expected)
    assert all(len(values) == 1 for values in textures_by_label.values())
    assert textures_by_label["T1"].isdisjoint(textures_by_label["T2"])


@pytest.mark.parametrize("population", ["U", "H"])
def test_native_population_denominators_and_weighted_rates(corpus, population):
    db, _ = corpus
    date = "2026-01-01" if population == "U" else "2026-01-02"
    result = measure_checkthrough(db, date_from=date, date_to=date + " 23:59:59")
    for line in ("R1", "R2"):
        counts = result["lines"][line]
        assert [counts[f"D{i:02}"] for i in range(9, 14)] == [500, 500, 400, 75, 25]
        assert counts["censored"] == 0
        assert counts["D11"] + counts["D12"] + counts["D13"] == counts["D10"]


@pytest.mark.parametrize("population", ["U", "H"])
def test_grouped_native_evidence_retains_texture_and_line(corpus, population):
    db, _ = corpus
    date = "2026-01-01" if population == "U" else "2026-01-02"
    result = grouped_summary(db, date_from=date, date_to=date + " 23:59:59")
    assert len(result["groups"]) == 4
    for line in ("R1", "R2"):
        groups = [row for row in result["groups"] if row["line"] == line]
        assert len(groups) == 2
        assert all(row["texture"] is not None and row["seats"] == 6 for row in groups)
        assert all(row["stake_cents"] == 100 and row["sizing"] == "pot" for row in groups)
        assert sorted((r["decisions"], r["folds"], r["calls"], r["raises"]) for r in groups) == sorted(
            (sum(counts), *counts) for counts in COUNTS[population].values()
        )
        total = result["line_totals"][line]
        assert (total["decisions"], total["folds"], total["calls"], total["raises"]) == (500, 400, 75, 25)
        assert total["hands"] == 500
    # The repeated synthetic respondent is a single player, so the complete
    # partition and totals must be withheld despite the large hand count.
    exported = build_checkthrough_export(result)
    assert exported["suppression"]["withheld"] is True
    assert exported["groups"] == [] and exported["line_totals"] is None
    assert canonical_json(exported) == canonical_json(build_checkthrough_export(result))
    # The parametrized module fixture runs one backend at a time. Compare
    # complete public summaries across the requested engines in this run.
    serialized = canonical_json({"summary": result, "export": exported})
    reference = _PARITY_REFERENCE.setdefault(population, serialized)
    assert serialized == reference


def test_duplicate_persisted_decisions_are_not_counted_twice(monkeypatch):
    row = (1, 8, 0, "bets", 750, 1500, 10000, 9650, False, 0, 6, 100, "2026-01-01", 17, 1, None)

    class Cursor:
        def __init__(self):
            self.rows = []

        def execute(self, sql, *_):
            self.rows = [(1, "player", 8)] if sql == "SELECT 1" else [row, row]

        def fetchall(self):
            return self.rows

    db = SimpleNamespace(get_cursor=Cursor)
    monkeypatch.setattr(study, "_backend_name", lambda _: "sqlite")
    monkeypatch.setattr(study, "_placeholder", lambda _: "?")
    monkeypatch.setattr(
        study, "compile_decision_ids", lambda *_: CompiledQuery("SELECT 1", (), (), "opportunities")
    )
    assert len(study._events(db, "line", "river", "BB")) == 1


def test_raise_without_rights_is_censored(monkeypatch):
    event = study.StageEvent(1, 8, 0, "bets", 750, 1500, 10000, 750, True, 0, 6, 100, "2026-01-01", 17, 1, None)

    def events(_db, line, *_args, **_kwargs):
        return [event] if line == "srp_btn_checks_through_bb_checked" else []

    monkeypatch.setattr(study, "_events", events)
    monkeypatch.setattr(study, "_responses", lambda *_: {(1, 9): (-2, "raises", 750, 3, 2, 4)})
    result = study.measure_checkthrough(object())["lines"]["R1"]
    assert (result["D09"], result["D10"], result["D13"], result["censored"]) == (1, 0, 0, 1)


def test_cluster_counts_use_distinct_local_entities():
    a = study.LocalExposure(1, 8, 2, 3, "R1", 17, 6, 100, "25_to_50", "2026-01", "pot", "folds")
    b = study.LocalExposure(1, 9, 2, 4, "R1", 17, 6, 100, "25_to_50", "2026-01", "pot", "calls")
    c = study.LocalExposure(2, 8, None, None, "R1", 17, 6, 100, "25_to_50", "2026-01", "pot", "raises")
    counts = study._counts([a, b, c])
    assert (counts["decisions"], counts["hands"], counts["players"], counts["sessions"]) == (3, 2, None, None)
    assert (counts["folds"], counts["calls"], counts["raises"]) == (1, 1, 1)


def test_export_rates_are_weighted_and_small_cells_withheld():
    def group(texture, decisions, folds, calls, raises):
        return dict(
            line="R1",
            texture=texture,
            seats=6,
            stake_cents=100,
            depth="25_to_50",
            month="2026-01",
            sizing="pot",
            decisions=decisions,
            hands=decisions,
            players=min(10, decisions),
            sessions=min(10, decisions),
            folds=folds,
            calls=calls,
            raises=raises,
            censored=0,
        )

    empty = dict(decisions=0, hands=0, players=0, sessions=0, folds=0, calls=0, raises=0, censored=0)
    total = dict(decisions=500, hands=500, players=20, sessions=20, folds=400, calls=75, raises=25, censored=0)
    summary = {
        "schema": "fpdb-plo4-checkthrough-groups/v1",
        "window": {"from": None, "to": None},
        "groups": [group(1, 100, 40, 45, 15), group(2, 400, 360, 30, 10)],
        "line_totals": {"R1": total, "R2": empty},
    }
    exported = build_checkthrough_export(summary)
    assert exported["line_totals"]["R1"]["responses"]["fold"]["rate"] == 0.8
    assert exported["suppression"]["withheld"] is False
    summary["groups"][0] = group(1, 2, 1, 1, 0)
    summary["line_totals"]["R1"] = dict(
        decisions=402, hands=402, players=10, sessions=10, folds=361, calls=31, raises=10, censored=0
    )
    exported = build_checkthrough_export(summary)
    assert exported["suppression"]["withheld"] is True
    assert exported["groups"] == [] and exported["line_totals"] is None
    assert "player_id" not in canonical_json(exported)


@pytest.mark.parametrize("heads_up_table_size", [2, 6])
def test_native_heads_up_table_is_distinct_from_six_max(tmp_path, heads_up_table_size):
    config = _config(tmp_path, "sqlite")
    db = Database(config)
    db.recreate_tables()
    files = []
    for number, line in enumerate(("R1", "R2"), start=1):
        hand = _native_hand(number, "U", "T1", line, "calls")
        # Native heads-up has the button post the small blind. There is no
        # dead small blind, so the pot and the exact pot bet are both 7.00.
        hand = hand.replace("6-max Seat #3 is the button", f"{heads_up_table_size}-max Seat #3 is the button")
        for seat in (
            "Seat 1: Anna ($100.00 in chips)\n",
            "Seat 2: Boris ($100.00 in chips)\n",
            "Seat 4: Dave ($100.00 in chips)\n",
            "Seat 6: Frank ($100.00 in chips)\n",
            "Frank: folds\n",
            "Anna: folds\n",
            "Boris: folds\n",
            "Dave: folds\n",
        ):
            hand = hand.replace(seat, "")
        hand = hand.replace("Dave: posts small blind", "Cara: posts small blind")
        hand = hand.replace("$7.50", "$7.00").replace("$22.50", "$21.00")
        files.append(hand)
    files.extend(_native_hand(number, "U", "T1", line, "calls") for number, line in enumerate(("R1", "R2"), start=3))
    path = tmp_path / "heads-up.txt"
    path.write_text("\n".join(files), encoding="utf-8")
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.setCallHud(False)
    importer.set_progress_callbacks(lambda _total: None, lambda _path, _count: None, lambda: None)
    importer.database = db
    importer.addImportFile(str(path), "PokerStars", source_declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE))
    try:
        result = importer.runImport()
        assert result[4] == 0 and result[0] == 4, result
        grouped = grouped_summary(db)
        expected = [
            ("R1", 2, 1, 1),
            ("R1", 6, 1, 1),
            ("R2", 2, 1, 1),
            ("R2", 6, 1, 1),
        ]
        if heads_up_table_size == 6:
            expected = [("R1", 6, 2, 2), ("R2", 6, 2, 2)]
        assert sorted((r["line"], r["seats"], r["decisions"], r["calls"]) for r in grouped["groups"]) == expected
        cursor = db.get_cursor()
        cursor.execute("SELECT id, siteHandNo FROM Hands")
        hand_numbers = {int(hand): str(site) for hand, site in cursor.fetchall()}
        studies = {s.id: s for s in builtin_studies().studies}
        ids = ("plo_river_srp_bb_facing_pot_after_checks", "plo_river_srp_btn_facing_pot_after_checks")
        for study_id, expected in zip(ids, ((1, 3), (2, 4)), strict=True):
            query = Query("opportunities", filters=studies[study_id].base_filters)
            actual = {hand_numbers[int(hand)] for hand in run_hand_ids(db, query)}
            assert actual == {str(8900000000 + n) for n in expected}
        # Unknown format flags cannot certify the hand as eligible.
        for update in (
            "UPDATE Hands SET runItTwice = NULL WHERE siteHandNo = ?",
            "UPDATE Hands SET bombPot = NULL WHERE siteHandNo = ?",
            "UPDATE Hands SET splashPot = NULL WHERE siteHandNo = ?",
        ):
            cursor.execute("SAVEPOINT wave2_unknown")
            try:
                cursor.execute(update, ("8900000001",))
                grouped = grouped_summary(db)
                assert sum(r["decisions"] for r in grouped["groups"] if r["line"] == "R1") == 1
                query = Query("opportunities", filters=studies[ids[0]].base_filters)
                actual = {hand_numbers[int(hand)] for hand in run_hand_ids(db, query)}
                assert actual == {"8900000003"}
            finally:
                cursor.execute("ROLLBACK TO wave2_unknown")
                cursor.execute("RELEASE wave2_unknown")
    finally:
        db.disconnect()


def test_line_roles_and_outcomes_are_separate(monkeypatch):
    a = study.StageEvent(1, 8, 0, "bets", 750, 1500, 10000, 9650, False, 0, 6, 100, "2026-01-01", 17, 1, None)
    b = study.StageEvent(2, 8, -2, "bets", 750, 1500, 10000, 9650, False, 0, 6, 100, "2026-01-01", 17, 1, None)

    def events(_db, line, *_args, **_kwargs):
        return {"srp_btn_checks_through_bb_checked": [a], "srp_btn_checks_through": [b]}.get(line, [])

    monkeypatch.setattr(study, "_events", events)
    monkeypatch.setattr(
        study,
        "_responses",
        lambda *_: {
            (1, 9): (-2, "folds", 750, study.BOARD_STREET_INDEX["river"], 2, 4),
            (2, 9): (0, "raises", 750, study.BOARD_STREET_INDEX["river"], 2, 5),
        },
    )
    lines = study.measure_checkthrough(object())["lines"]
    assert (lines["R1"]["D11"], lines["R1"]["D13"]) == (1, 0)
    assert (lines["R2"]["D11"], lines["R2"]["D13"]) == (0, 1)


def test_stored_multiway_flag_excludes_a_hand(synthetic_db):
    before = study.measure_checkthrough(synthetic_db)["lines"]["R1"]["D09"]
    event = study._events(synthetic_db, "srp_btn_checks_through_bb_checked", "river", "BTN", "bets")[0]
    cursor = synthetic_db.get_cursor()
    cursor.execute("SAVEPOINT wave2_multiway")
    try:
        cursor.execute("UPDATE Hands SET playersAtStreet1 = 3 WHERE id = ?", (event.hand,))
        assert study.measure_checkthrough(synthetic_db)["lines"]["R1"]["D09"] == before - 1
    finally:
        cursor.execute("ROLLBACK TO wave2_multiway")
        cursor.execute("RELEASE wave2_multiway")
