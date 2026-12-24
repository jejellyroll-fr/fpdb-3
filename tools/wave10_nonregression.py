"""Offline Wave 10 comparison on repository fixtures in a fresh SQLite database.

Run from each revision with PYTHONPATH pointing at that revision. Outputs contain
only aggregate timings and hashes, never hand histories or player names.
"""

import argparse
import hashlib
import json
import math
import resource
import statistics
import sys
import tempfile
import time
from pathlib import Path

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.research_draw_advantage import run_draw_advantage_research
from tests.helpers.analytics_golden import build_config

FIXTURES = (
    "tests/fixtures/hands/pokerstars/holdem/cash_nl_6max.txt",
    "tests/fixtures/hands/pokerstars/holdem/5card_omaha.txt",
    "tests/fixtures/hands/pokerstars/holdem/omaha_hilo.txt",
    "tests/fixtures/hands/pokerstars/stud/7stud.txt",
    "tests/fixtures/hands/pokerstars/stud/razz.txt",
    "tests/fixtures/hands/pokerstars/draw/5card_draw.txt",
    "tests/fixtures/hands/pokerstars/draw/triple_draw.txt",
    "tests/fixtures/hands/pokerstars/draw/badugi.txt",
    "tests/fixtures/hands/pokerstars/mixed/horse.txt",
    "regression-test-files/cash/Stars/Flop/PLO-6max-USD-0.50-1.00-201204.shows.2.txt",
    "regression-test-files/cash/Stars/Stud/7-StudHL-USD-0.04-0.08-200911.txt",
    "regression-test-files/cash/Stars/Draw/2-7 Single Draw-NL-USD-0.25-0.50-201106.standspat.txt",
    "regression-test-files/cash/KingsClub/Draw/A5-3-Draw-Limit-USD-44-88-202010.txt",
    "regression-test-files/cash/Merge/Draw/A5-3-Draw-Limit-USD-0.50-1-201105.Sample.txt",
)

# Existing per-player, per-hand counters used by the HUD. The action stream is
# compared separately at decision granularity.
COUNTERS = (
    "street0VPIChance",
    "street0VPI",
    "street0AggrChance",
    "street0Aggr",
    "street0_3BChance",
    "street0_3BDone",
    "street0_4BChance",
    "street0_4BDone",
    "street0_FoldTo3BChance",
    "street0_FoldTo3BDone",
    "street0_FoldTo4BChance",
    "street0_FoldTo4BDone",
    "stealChance",
    "stealDone",
    "street0_SqueezeChance",
    "street0_SqueezeDone",
    "street1CBChance",
    "street1CBDone",
    "foldToStreet1CBChance",
    "foldToStreet1CBDone",
    "street1CheckCallRaiseChance",
    "street1CheckCallDone",
    "street1CheckRaiseDone",
    "street1Calls",
    "street1Bets",
    "street1Raises",
    "street2Calls",
    "street2Bets",
    "street2Raises",
    "street3Calls",
    "street3Bets",
    "street3Raises",
    "sawShowdown",
    "wonAtSD",
    "wonWhenSeenStreet1",
    "street1Aggr",
    "street2Aggr",
    "street3Aggr",
    "street4Aggr",
    "street1Discards",
    "street2Discards",
    "street3Discards",
    "street1CheckCallDone",
    "street2CheckCallDone",
    "street3CheckCallDone",
    "street4CheckCallDone",
    "street1CheckRaiseDone",
    "street2CheckRaiseDone",
    "street3CheckRaiseDone",
    "street4CheckRaiseDone",
)


def summary(values):
    ordered = sorted(values)
    return {
        "n": len(values),
        "median_ms": round(statistics.median(values) * 1000, 3),
        "p95_ms": round(ordered[math.ceil(0.95 * len(values)) - 1] * 1000, 3),
    }


def digest(rows):
    return hashlib.sha256(json.dumps(rows, separators=(",", ":"), default=str).encode()).hexdigest()


def snapshot(db):
    cursor = db.connection.cursor()
    cursor.execute(
        "SELECT H.siteHandNo, G.category, G.mix, P.name, "
        + ", ".join("HP." + col for col in COUNTERS)
        + " FROM HandsPlayers HP JOIN Hands H ON H.id=HP.handId"
        " JOIN Gametypes G ON G.id=H.gametypeId JOIN Players P ON P.id=HP.playerId"
        " ORDER BY H.siteHandNo, P.name"
    )
    players = cursor.fetchall()
    cursor.execute(
        "SELECT H.siteHandNo, G.category, P.name, A.actionNo, A.street,"
        " A.actionType, A.amount, A.raiseTo, A.allIn, A.numDiscarded"
        " FROM HandsActions A JOIN Hands H ON H.id=A.handId"
        " JOIN Gametypes G ON G.id=H.gametypeId JOIN Players P ON P.id=A.playerId"
        " ORDER BY H.siteHandNo, A.actionNo, P.name"
    )
    actions = cursor.fetchall()
    cursor.execute(
        "SELECT H.siteHandNo, G.category, P.name, S.actionNo, S.street, S.streetName,"
        " S.potType, S.facingAction, S.betLevelFaced, S.toCall, S.potBefore,"
        " S.playersInHand, S.isAggressor, S.isPreflopAggressor"
        " FROM HandsSituations S JOIN Hands H ON H.id=S.handId"
        " JOIN Gametypes G ON G.id=H.gametypeId JOIN Players P ON P.id=S.playerId"
        " ORDER BY H.siteHandNo, S.actionNo, P.name"
    )
    situations = cursor.fetchall()
    categories = sorted({row[1] for row in players})
    return {
        category: {
            "player_rows": sum(row[1] == category for row in players),
            "action_rows": sum(row[1] == category for row in actions),
            "situation_rows": sum(row[1] == category for row in situations),
            "mixes": sorted({row[2] for row in players if row[1] == category and row[2]}),
            "player_counters_sha256": digest([row for row in players if row[1] == category]),
            "actions_sha256": digest([row for row in actions if row[1] == category]),
            "situations_sha256": digest([row for row in situations if row[1] == category]),
        }
        for category in categories
    }


class CountingCursor:
    def __init__(self, cursor, count):
        self.cursor = cursor
        self.count = count

    def execute(self, *args, **kwargs):
        self.count[0] += 1
        self.cursor.execute(*args, **kwargs)
        return self

    def executemany(self, *args, **kwargs):
        self.count[0] += 1
        self.cursor.executemany(*args, **kwargs)
        return self

    def __getattr__(self, name):
        return getattr(self.cursor, name)

    def __iter__(self):
        return iter(self.cursor)


class CountingConnection:
    def __init__(self, connection, count):
        self.connection = connection
        self.count = count

    def cursor(self, *args, **kwargs):
        return CountingCursor(self.connection.cursor(*args, **kwargs), self.count)

    def execute(self, *args, **kwargs):
        self.count[0] += 1
        return self.connection.execute(*args, **kwargs)

    def executemany(self, *args, **kwargs):
        self.count[0] += 1
        return self.connection.executemany(*args, **kwargs)

    def __getattr__(self, name):
        return getattr(self.connection, name)


def measure(db, operation):
    original = db.connection
    count = [0]
    db.connection = CountingConnection(original, count)
    try:
        start = time.perf_counter()
        result = operation()
        return result, time.perf_counter() - start, count[0]
    finally:
        db.connection = original


def run(root, repeats):
    times = {key: [] for key in ("import", "rebuild", "research_cold", "research_warm", "hud")}
    counts = {key: [] for key in ("import", "research_cold", "research_warm", "hud", "rebuild")}
    snapshots, sizes, hand_counts, duplicates = [], [], [], []
    for _ in range(repeats):
        with tempfile.TemporaryDirectory(prefix="fpdb-wave10-bench-") as directory:
            config = build_config(Path(directory))
            db = Database(config)
            db.recreate_tables()
            importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
            importer.database = db
            try:

                def add_files():
                    for path in FIXTURES:
                        site = "KingsClub" if "/KingsClub/" in path else "Merge" if "/Merge/" in path else "PokerStars"
                        importer.addImportFile(str(root / path), site)

                add_files()
                result, elapsed, count = measure(db, importer.runImport)
                imported = result[0]
                times["import"].append(elapsed)
                counts["import"].append(count)
                hand_counts.append(imported)
                snapshots.append(snapshot(db))
                add_files()
                duplicates.append(importer.runImport()[0])
                for i in range(6):
                    _, elapsed, count = measure(db, lambda: run_draw_advantage_research(db, {}))
                    key = "research_cold" if i == 0 else "research_warm"
                    times[key].append(elapsed)
                    counts[key].append(count)
                _, elapsed, count = measure(db, lambda: db.rebuild_cache(None, None, "HudCache"))
                times["rebuild"].append(elapsed)
                counts["rebuild"].append(count)
                assert snapshot(db) == snapshots[-1], "duplicate import or rebuild changed stored facts"
                cursor = db.connection.cursor()
                cursor.execute("SELECT gametypeId FROM Hands ORDER BY id LIMIT 1")
                gametype = cursor.fetchone()[0]
                cursor.execute(
                    "SELECT DISTINCT HP.playerId FROM HandsPlayers HP JOIN Hands H ON H.id=HP.handId"
                    " WHERE H.gametypeId=? LIMIT 6",
                    (gametype,),
                )
                players = [row[0] for row in cursor.fetchall()]
                for _ in range(5):
                    _, elapsed, count = measure(db, lambda: db.get_stats_for_players(players, gametype))
                    times["hud"].append(elapsed)
                    counts["hud"].append(count)
                sizes.append((Path(directory) / "golden.sqlite3").stat().st_size)
            finally:
                importer.close()
                db.disconnect()
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return {
        "hands": hand_counts,
        "duplicate_imports": duplicates,
        "timings": {key: summary(value) for key, value in times.items()},
        "sql_execute_counts": counts,
        "sqlite_bytes": sizes,
        "peak_rss_bytes": rss if sys.platform == "darwin" else rss * 1024,
        "snapshots_identical_between_repeats": all(s == snapshots[0] for s in snapshots),
        "snapshots": snapshots[0],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not 1 <= args.repeats <= 10:
        parser.error("--repeats must be between 1 and 10")
    args.output.write_text(json.dumps(run(args.root.resolve(), args.repeats), indent=2) + "\n")
