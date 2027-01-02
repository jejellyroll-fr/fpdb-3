"""GGPoker paid entries and aggregate prizes (#2053)."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.GGPokerSummary import GGPokerSummary
from fpdb_3_legacy.GuiTourneyPlayerStats import GuiTourneyPlayerStats
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.tourney_results import (
    BY_BUYIN,
    TOURNEY_RESULTS_QUERY,
    group_key,
    result_from_row,
    running_curves,
    summarize,
)
from tests.helpers.analytics_golden import build_config
from tests.helpers.native_wave2_sql import _server_settings
from tests.helpers.summary_regression import make_summary

HANDS = Path(__file__).parent / "fixtures" / "hands" / "ggpoker" / "spin_gold_2025.txt"
EXAMPLE_CONFIG = Path(__file__).resolve().parents[1] / "HUD_config.xml.example"


def summary_text(reentries: int, ranked: bool = True) -> str:
    word = "re-entry" if reentries == 1 else "re-entries"
    return (
        "Tournament #900000034, Daily, Hold'em No Limit\n"
        "Buy-in: $10+$1\n"
        "10 Players\n"
        "Tournament started 2026/01/15 21:00:00\n"
        + ("2nd : Hero, $30.00\n" if ranked else "")
        + f"You finished in 2nd place.\nYou made {reentries} {word} and received a total of $30.00.\n"
    )


def import_summary(tmp_path, text):
    config = build_config(tmp_path, config_file=EXAMPLE_CONFIG)
    Database(config).recreate_tables()
    path = tmp_path / "summary.txt"
    path.write_text(text, encoding="utf-8")
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = Database(config)
    assert importer.addImportFile(str(path), "auto")
    try:
        assert importer.runImport()[4] == 0
    finally:
        importer.close()
    return config, path


def results(config):
    db = Database(config)
    try:
        cursor = db.get_cursor()
        cursor.execute(
            TOURNEY_RESULTS_QUERY.replace("<nametest>", "(SELECT id FROM Players WHERE name = 'Hero')")
            .replace("<sitetest>", "")
            .replace("<seats_test>", "> 0")
            .replace("<startdate_test>", "2000-01-01")
            .replace("<enddate_test>", "2100-01-01")
        )
        names = [col[0] for col in cursor.description]
        return [result_from_row(dict(zip(names, row, strict=True))) for row in cursor.fetchall()]
    finally:
        db.close_connection()


def graph(config, buyin=1000):
    db = Database(config)
    query = (
        db.sql.query["tourneyGraphType"]
        .replace("<player_test>", "(SELECT id FROM Players WHERE name = 'Hero')")
        .replace("<site_test>", "(27)")
        .replace("<tourney_cat>", "('holdem')")
        .replace("<tourney_lim>", "('nl')")
        .replace("<tourney_buyin>", f"({buyin})")
        .replace("<currency_test>", "")
        .replace("<startdate_test>", "2000-01-01")
        .replace("<enddate_test>", "2100-01-01")
    )
    try:
        cursor = db.get_cursor()
        cursor.execute(query)
        return [tuple(row) for row in cursor.fetchall()]
    finally:
        db.close_connection()


def detailed(config):
    db = Database(config)
    tab = SimpleNamespace(
        db=db,
        detailFilters=[],
        filters=SimpleNamespace(getDates=lambda: ("2000-01-01", "2100-01-01"), getTourneyFormat=lambda: "all"),
    )
    query = GuiTourneyPlayerStats.refineQuery(tab, db.sql.query["tourneyPlayerDetailedStats"], 0, [], [1], [27], None)
    try:
        cursor = db.get_cursor()
        cursor.execute(query)
        names = [col[0].lower() for col in cursor.description]
        return [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]
    finally:
        db.close_connection()


@pytest.mark.parametrize(
    ("reentries", "ranked", "net"),
    [(0, True, 19), (1, True, 8), (2, True, -3), (0, False, 19), (1, False, 8)],
    ids=["GG-00", "GG-01", "GG-02", "GG-03", "GG-04"],
)
def test_paid_reentries_after_import_and_reload(tmp_path, reentries, ranked, net):
    config, _ = import_summary(tmp_path, summary_text(reentries, ranked))
    rows = results(config)
    (total,) = summarize(rows).values()
    assert total.cost == pytest.approx(11 * (1 + reentries))
    assert total.won == pytest.approx(30)
    assert total.net == pytest.approx(net)
    assert total.roi == pytest.approx(100 * net / (11 * (1 + reentries)))
    assert len(rows) == 1
    assert rows[0].paid_entries == reentries + 1
    assert running_curves(rows).net[-1] == pytest.approx(net)
    assert [row[1] for row in graph(config)] == [net * 100]
    assert group_key(BY_BUYIN, rows[0]) == ("USD", 11)
    (stats,) = detailed(config)
    assert stats["spent"] == pytest.approx(11 * (1 + reentries))
    assert stats["won"] == pytest.approx(30)
    assert stats["net"] == pytest.approx(net)
    assert stats["roi"] == pytest.approx(total.roi)


def test_freeroll_cash_prize_is_not_a_currency_mismatch(tmp_path):
    config, _ = import_summary(tmp_path, summary_text(0))
    db = Database(config)
    cursor = db.get_cursor()
    cursor.execute("UPDATE TourneyTypes SET currency = 'FREE', buyIn = 0, fee = 0")
    db.commit()
    (row,) = results(config)
    assert (row.currency, row.cost, row.won, row.known) == ("USD", 0, 30, True)
    assert [point[1] for point in graph(config, 0)] == [3000]
    assert summarize([row])["USD"].roi is None


@pytest.mark.parametrize("order", ["hands-first", "summary-first"])
def test_hands_summary_and_repeat_do_not_duplicate_entries(tmp_path, order):
    config = build_config(tmp_path, config_file=EXAMPLE_CONFIG)
    Database(config).recreate_tables()
    check_hands_summary_order(config, tmp_path, order)


def check_hands_summary_order(config, tmp_path, order):
    """Check the same import orders and projections on every SQL backend."""
    summary = tmp_path / "summary.txt"
    summary.write_text(summary_text(2), encoding="utf-8")
    hands = tmp_path / "hands.txt"
    hands.write_text(HANDS.read_text(encoding="utf-8").replace("249773363", "900000034"), encoding="utf-8")
    files = [hands, summary] if order == "hands-first" else [summary, hands]
    for path in [*files, summary, hands]:
        importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
        importer.database = Database(config)
        try:
            assert importer.addImportFile(str(path), "auto")
            assert importer.runImport()[4] == 0
        finally:
            importer.close()
    (row,) = results(config)
    assert row.paid_entries == 3
    assert row.cost == pytest.approx(33)
    assert row.won == pytest.approx(30)
    assert [r[1] for r in graph(config)] == [-300]
    assert running_curves([row]).roi == pytest.approx([-100 * 3 / 33])
    (stats,) = detailed(config)
    assert (stats["spent"], stats["won"], stats["net"]) == pytest.approx((33, 30, -3))


def test_hands_alone_have_unknown_result(tmp_path):
    from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
    config = build_config(tmp_path, config_file=EXAMPLE_CONFIG)
    Database(config).recreate_tables()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = Database(config)
    assert importer.addImportFile(str(HANDS), "auto", source_declaration=SourceDeclaration("GGPoker", SourceKind.NATIVE))
    importer.runImport()
    (row,) = results(config)
    assert not row.known
    assert graph(config) == []


def test_reimport_over_an_old_single_entry_keeps_the_prize_once(tmp_path):
    old = summary_text(2).replace(
        "You made 2 re-entries and received a total of $30.00.", "You received a total of $30.00."
    )
    config, path = import_summary(tmp_path, old)
    path.write_text(summary_text(2), encoding="utf-8")
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = Database(config)
    try:
        assert importer.addImportFile(str(path), "auto")
        assert importer.runImport()[4] == 0
    finally:
        importer.close()
    (row,) = results(config)
    assert (row.paid_entries, row.cost, row.won) == (3, 33, 30)


def reimport_summary(config, path, text):
    path.write_text(text, encoding="utf-8")
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = Database(config)
    try:
        assert importer.addImportFile(str(path), "auto")
        return importer.runImport()[4]
    finally:
        importer.close()


@pytest.mark.parametrize("count", [0, 1])
def test_reimport_with_fewer_explicit_entries_is_refused_without_deleting_data(tmp_path, count):
    config, path = import_summary(tmp_path, summary_text(2))
    assert reimport_summary(config, path, summary_text(count)) == 1
    (row,) = results(config)
    assert (row.paid_entries, row.cost, row.won) == (3, 33, 30)


@pytest.mark.parametrize("count", [2, 3])
def test_reimport_updates_a_corrected_aggregate_prize_once(tmp_path, count):
    config, path = import_summary(tmp_path, summary_text(2))
    corrected = summary_text(count).replace("$30.00", "$40.00")
    assert reimport_summary(config, path, corrected) == 0
    assert reimport_summary(config, path, corrected) == 0
    (row,) = results(config)
    assert (row.paid_entries, row.cost, row.won) == (count + 1, 11 * (count + 1), 40)
    assert [point[1] for point in graph(config)] == [(40 - 11 * (count + 1)) * 100]


def test_ticket_without_cash_evidence_is_unknown():
    text = summary_text(1, ranked=False).replace("received a total of $30.00", "won a tournament ticket")
    summary = make_summary(GGPokerSummary, text, "GGPoker", 27)
    summary.parseSummary()
    assert [call.args[2] for call in summary.addPlayer.call_args_list] == [None, None]  # pylint: disable=no-member


@pytest.mark.parametrize(
    ("text", "currency", "prizes"),
    [
        (summary_text(1).replace("$", "C$"), "CAD", [3000, 0]),
        (summary_text(1).replace("total of $", "total of C$"), "USD", [None, None]),
        (summary_text(1).replace("$30.00", "$0.00"), "USD", [0, 0]),
        (summary_text(1).replace("total of $30.00", "a tournament ticket"), "USD", [3000, 0]),
    ],
)
def test_reentry_currency_and_missing_evidence(text, currency, prizes):
    summary = make_summary(GGPokerSummary, text, "GGPoker", 27)
    summary.parseSummary()
    assert summary.currency == currency
    assert [call.args[2] for call in summary.addPlayer.call_args_list] == prizes  # pylint: disable=no-member


@pytest.mark.parametrize("mutation", ["drop-entry", "double-prize", "extra-fee"])
def test_independent_ledger_detects_corruption(tmp_path, mutation):
    config, _ = import_summary(tmp_path, summary_text(2))
    db = Database(config)
    cursor = db.get_cursor()
    if mutation == "drop-entry":
        cursor.execute("DELETE FROM TourneysPlayers WHERE entryId = 2")
    elif mutation == "double-prize":
        cursor.execute("UPDATE TourneysPlayers SET winnings = winnings * 2 WHERE winnings > 0")
    else:
        cursor.execute("UPDATE TourneyTypes SET fee = fee + 1")
    db.commit()
    (row,) = results(config)
    assert (round(row.cost * 100), round(row.won * 100)) != (3300, 3000)


def _cert_settings(backend):
    if os.environ.get("GITHUB_JOB") == "database-integration":
        # These databases are created exclusively for this test by the CI job.
        assert os.environ.get("GITHUB_ACTIONS") == "true"
        assert os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
        assert backend in os.environ.get("FPDB_TEST_DATABASES", "").split(",")
        name, port = ("fpdb_gg_2053", 3306) if backend == "mysql" else ("fpdb_gg_2053", 5432)
        return "127.0.0.1", name, "fpdb", "fpdb", port
    return _server_settings(backend)


def _assert_empty_server(backend, settings):
    host, name, user, password, port = settings
    if backend == "postgresql":
        import psycopg

        connection = psycopg.connect(host=host, dbname=name, user=user, password=password, port=port)
        catalogue = "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = 'public'"
    else:
        import pymysql

        connection = pymysql.connect(host=host, database=name, user=user, password=password, port=port)
        catalogue = "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = DATABASE()"
    try:
        with connection.cursor() as cursor:
            cursor.execute(catalogue)
            assert cursor.fetchone()[0] == 0, "refusing to replace an existing database"
            if backend == "mysql" and os.environ.get("GITHUB_JOB") == "database-integration":
                cursor.execute("SELECT VERSION()")
                version = cursor.fetchone()[0]
                assert version.startswith("8.4.") and "mariadb" not in version.lower(), version
    finally:
        connection.close()


def _cert_config(tmp_path, backend, settings):
    host, name, user, password, port = settings
    config = build_config(tmp_path, config_file=EXAMPLE_CONFIG)
    params = config.get_db_parameters()
    params.update({"db-server": backend, "db-backend": Database.PGSQL if backend == "postgresql"
                   else Database.MYSQL_INNODB, "db-host": host, "db-port": port,
                   "db-databaseName": name, "db-name": name, "db-path": "",
                   "db-user": user, "db-password": password})
    config.get_db_parameters = lambda: params
    settings = config.get_import_parameters()
    settings.update({"cacheSessions": False, "callFpdbHud": False})
    config.get_import_parameters = lambda: settings
    return config


@pytest.mark.integration
@pytest.mark.parametrize("backend", ["postgresql", "mysql"])
def test_paid_reentries_on_disposable_server(tmp_path, backend):
    if os.environ.get("FPDB_2053_SQL_CERT") != "1":
        pytest.skip("requires a fresh disposable SQL certification database")
    settings = _cert_settings(backend)
    _assert_empty_server(backend, settings)
    config = _cert_config(tmp_path, backend, settings)
    for reentries, net in ((0, 19), (1, 8), (2, -3)):
        # Recreate only the dedicated database whose emptiness was checked above.
        db = Database(config)
        try:
            db.recreate_tables()
        finally:
            db.close_connection()
        path = tmp_path / "summary.txt"
        path.write_text(summary_text(reentries), encoding="utf-8")
        for _ in range(2):
            importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
            importer.database = Database(config)
            try:
                assert importer.addImportFile(str(path), "auto")
                assert importer.runImport()[4] == 0
            finally:
                importer.close()
        (row,) = results(config)
        cost = 11 * (1 + reentries)
        assert (row.paid_entries, round(row.cost * 100), round(row.won * 100)) == (1 + reentries, cost * 100, 3000)
        assert [r[1] for r in graph(config)] == [net * 100]
        assert running_curves([row]).roi == pytest.approx([100 * net / cost])
        (stats,) = detailed(config)
        assert stats["net"] == pytest.approx(net)
        assert float(stats["roi"]) == pytest.approx(100 * net / cost)

    corrected = summary_text(2).replace("$30.00", "$40.00")
    assert reimport_summary(config, path, corrected) == 0
    assert reimport_summary(config, path, summary_text(1)) == 1
    (row,) = results(config)
    assert (row.paid_entries, row.cost, row.won) == (3, 33, 40)

    for order in ("hands-first", "summary-first"):
        db = Database(config)
        try:
            db.recreate_tables()
        finally:
            db.close_connection()
        check_hands_summary_order(config, tmp_path, order)


def test_rejected_reentry_summary_does_not_update_tournament_metadata(tmp_path):
    config, path = import_summary(tmp_path, summary_text(2))

    def metadata():
        db = Database(config)
        try:
            cursor = db.get_cursor()
            cursor.execute("SELECT entries, prizepool FROM Tourneys")
            return cursor.fetchall()
        finally:
            db.close_connection()

    before = metadata()
    conflicting = summary_text(1).replace("10 Players", "11 Players\nTotal Prize Pool: $99.00")
    assert reimport_summary(config, path, conflicting) == 1
    assert metadata() == before
