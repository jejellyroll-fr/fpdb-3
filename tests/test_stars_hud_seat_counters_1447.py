"""Check source decisions at hand and seat granularity in SQL and HUD reads."""

from collections import Counter, defaultdict
from pathlib import Path

from fpdb_3_legacy import stats_preflop as hud_stats
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.database_hud_stats import _DEFAULT_HUD_PARAMS
from fpdb_3_legacy.Importer import Importer
from tests.helpers.analytics_golden import build_config
from tests.helpers.financial_corpus_sources import declare_native_stars_fixture
from tools.corpus.decision_reference import COLUMNS, compare_decisions, decisions
from tools.corpus.preflop_reference import reference

SOURCE = (
    Path(__file__).resolve().parents[1] / "regression-test-files/cash/Stars/Flop/NLHE-6max-USD-0.05-0.10-200911.txt"
)
SQL_COLUMNS = {
    **COLUMNS,
    "rfi": ("raiseFirstInChance", "raisedFirstIn"),
    "open_limp": ("street0OpenLimpChance", "street0OpenLimp"),
}
HUD_COLUMNS = {
    "vpip": ("vpip_opp", "vpip"),
    "pfr": ("pfr_opp", "pfr"),
    "steal": ("steal_opp", "steal"),
    "three_bet": ("tb_opp_0", "tb_0"),
    "four_bet": ("fb_opp_0", "fb_0"),
    "squeeze": ("sqz_opp_0", "sqz_0"),
    "rfi": ("rfi_opp_0", "rfi_0"),
    "open_limp": ("open_limp_opp", "open_limp"),
    "gp_limp": ("gp_limp_opp", "gp_limp"),
}
HUD_SOURCE_COLUMNS = {**SQL_COLUMNS, "gp_limp": ("street0OpenLimpChance", "cnt_gp_limp")}
FORMATTERS = {
    "vpip": hud_stats.vpip,
    "pfr": hud_stats.pfr,
    "steal": hud_stats.steal,
    "three_bet": hud_stats.three_B,
    "four_bet": hud_stats.four_B,
    "squeeze": hud_stats.squeeze,
    "rfi": hud_stats.rfi_total,
    "open_limp": hud_stats.open_limp,
    "gp_limp": hud_stats.gp_limp,
}


def source_hands():
    sources = {}
    for part in SOURCE.read_text(encoding="utf-8").split("PokerStars Game #")[1:]:
        sources[part.split(":", 1)[0]] = "PokerStars Game #" + part
    assert len(sources) == 78
    return sources


def import_fixture(config):
    db = Database(config)
    db.recreate_tables()
    db.close_connection()
    importer = Importer(None, {"testData": False, "threads": 1}, config)
    try:
        assert importer.addImportFile(str(SOURCE), "PokerStars")
        assert importer.runImport()[0] == 78
    finally:
        importer.close()


def read_rows(cursor):
    cursor.execute("SELECT id, siteHandNo FROM Hands")
    hands = {str(site): hand_id for hand_id, site in cursor.fetchall()}
    columns = tuple(column for pair in SQL_COLUMNS.values() for column in pair)
    cursor.execute("""
        SELECT h.siteHandNo, p.id, p.name,
               hp.street0VPIChance, hp.street0VPI, hp.street0AggrChance, hp.street0Aggr,
               hp.stealChance, hp.stealDone, hp.street0_3BChance, hp.street0_3BDone,
               hp.street0_4BChance, hp.street0_4BDone, hp.street0_SqueezeChance, hp.street0_SqueezeDone,
               hp.raiseFirstInChance, hp.raisedFirstIn, hp.street0OpenLimpChance, hp.street0OpenLimp,
               hp.cnt_gp_limp
        FROM HandsPlayers hp
        JOIN Hands h ON h.id=hp.handId JOIN Players p ON p.id=hp.playerId
    """)
    assert [description[0].lower() for description in cursor.description[3:]] == [
        column.lower() for column in (*columns, "cnt_gp_limp")
    ]
    stored = cursor.fetchall()
    assert len(stored) == 417
    rows = {}
    player_ids = {}
    for site, player_id, name, *values in stored:
        site = str(site)
        assert name not in rows.setdefault(site, {})
        rows[site][name] = dict(zip((*columns, "cnt_gp_limp"), values, strict=True))
        player_ids[site, name] = player_id
    return hands, rows, player_ids


def source_totals(sources, rows):
    totals = defaultdict(Counter)
    for site, source in sources.items():
        result = compare_decisions(source, rows[site])
        assert result["status"] == "pass", (site, result.get("findings"))
        flags = decisions(source)["flags"]
        for name, expected in reference(source)["rows"].items():
            for metric, pair in COLUMNS.items():
                totals[name].update(dict(zip(pair, flags[name][metric], strict=True)))
            for metric in ("rfi", "open_limp"):
                totals[name].update(dict(zip(SQL_COLUMNS[metric], expected[metric], strict=True)))
                assert [bool(rows[site][name][c]) for c in SQL_COLUMNS[metric]] == list(expected[metric])
            assert bool(rows[site][name]["cnt_gp_limp"]) == expected["open_limp"][1]
            totals[name]["cnt_gp_limp"] += expected["open_limp"][1]
    return totals


def check_hud(db, hands, rows, player_ids, totals):
    params = dict(_DEFAULT_HUD_PARAMS)
    for rebuilt in (False, True):
        if rebuilt:
            db.rebuild_cache(None, None, "HudCache")
        grouped = db.get_stats_from_hands(list(hands.values()), hud_params=params)
        assert grouped.keys() == set(hands.values())
        for site, hand_id in hands.items():
            single = db.get_stats_from_hand(hand_id, hud_params=params)
            for name in rows[site]:
                player = player_ids[site, name]
                assert player in single and player in grouped[hand_id]
                for metric, hud_columns in HUD_COLUMNS.items():
                    observed = tuple(single[player][c] for c in hud_columns)
                    assert observed == tuple(grouped[hand_id][player][c] for c in hud_columns), (
                        site,
                        name,
                        metric,
                        rebuilt,
                    )
                    # All-history HUD reads aggregate the declared fixture by player.
                    expected = tuple(totals[name][c] for c in HUD_SOURCE_COLUMNS[metric])
                    assert observed == expected, (site, name, metric, rebuilt)
                    check_display(single, player, metric, expected)


def check_display(stats, player, metric, expected):
    opportunities, done = expected
    displayed = FORMATTERS[metric](stats, player)
    if opportunities:
        assert displayed[0] == done / opportunities
        assert displayed[4] == f"({done}/{opportunities})"
    else:
        assert displayed[1] == "-"


def check_compensated_swap(cursor, sources, hands, rows, player_ids):
    # Swap a realized VPIP between two hands for the same player.
    # The aggregate is unchanged, but both source identities must fail.
    by_player = defaultdict(list)
    for site, players in rows.items():
        for name, row in players.items():
            by_player[name].append((site, bool(row["street0VPI"])))
    name, left, right = next(
        (name, a[0], b[0]) for name, entries in by_player.items() for a in entries for b in entries if a[1] and not b[1]
    )
    cursor.execute("SAVEPOINT source_swap")
    try:
        for site, value in ((left, 0), (right, 1)):
            cursor.execute(
                "UPDATE HandsPlayers SET street0VPI=? WHERE handId=? AND playerId=?",
                (value, hands[site], player_ids[site, name]),
            )
            assert cursor.rowcount == 1
        for site in (left, right):
            mutated = {player: dict(row) for player, row in rows[site].items()}
            cursor.execute(
                "SELECT street0VPI FROM HandsPlayers WHERE handId=? AND playerId=?",
                (hands[site], player_ids[site, name]),
            )
            mutated[name]["street0VPI"] = cursor.fetchone()[0]
            result = compare_decisions(sources[site], mutated)
            assert any(f["metric"] == "vpip" and f["reason"] == "decision_counter_mismatch" for f in result["findings"])
    finally:
        cursor.execute("ROLLBACK TO source_swap")
        cursor.execute("RELEASE source_swap")


def test_stars_source_seats_survive_sql_and_hud_reads(tmp_path, monkeypatch):
    declare_native_stars_fixture(monkeypatch, Path(__file__).resolve().parents[1])
    sources = source_hands()
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    import_fixture(config)
    db = Database(config)
    try:
        cursor = db.get_cursor()
        try:
            hands, rows, player_ids = read_rows(cursor)
            assert hands.keys() == sources.keys() == rows.keys()
            totals = source_totals(sources, rows)
            check_hud(db, hands, rows, player_ids, totals)
            check_compensated_swap(cursor, sources, hands, rows, player_ids)
        finally:
            cursor.close()
    finally:
        db.close_connection()
