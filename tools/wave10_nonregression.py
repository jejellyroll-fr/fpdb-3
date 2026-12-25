"""Offline Wave 10 comparison on repository fixtures in a fresh SQLite database.

Run from each revision with PYTHONPATH pointing at that revision. Outputs contain
only aggregate timings and hashes, never hand histories or player names.
"""

import argparse
import hashlib
import json
import math
import resource
import shutil
import statistics
import sys
import tempfile
import time
from functools import partial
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
        "HP.street0VPIChance, HP.street0VPI, HP.street0AggrChance, "
        "HP.street0Aggr, HP.street0_3BChance, HP.street0_3BDone, "
        "HP.street0_4BChance, HP.street0_4BDone, HP.street0_FoldTo3BChance, "
        "HP.street0_FoldTo3BDone, HP.street0_FoldTo4BChance, HP.street0_FoldTo4BDone, "
        "HP.stealChance, HP.stealDone, HP.street0_SqueezeChance, "
        "HP.street0_SqueezeDone, HP.street1CBChance, HP.street1CBDone, "
        "HP.foldToStreet1CBChance, HP.foldToStreet1CBDone, HP.street1CheckCallRaiseChance, "
        "HP.street1CheckCallDone, HP.street1CheckRaiseDone, HP.street1Calls, "
        "HP.street1Bets, HP.street1Raises, HP.street2Calls, "
        "HP.street2Bets, HP.street2Raises, HP.street3Calls, "
        "HP.street3Bets, HP.street3Raises, HP.sawShowdown, "
        "HP.wonAtSD, HP.wonWhenSeenStreet1, HP.street1Aggr, "
        "HP.street2Aggr, HP.street3Aggr, HP.street4Aggr, "
        "HP.street1Discards, HP.street2Discards, HP.street3Discards, "
        "HP.street1CheckCallDone, HP.street2CheckCallDone, HP.street3CheckCallDone, "
        "HP.street4CheckCallDone, HP.street1CheckRaiseDone, HP.street2CheckRaiseDone, "
        "HP.street3CheckRaiseDone, HP.street4CheckRaiseDone"
        " FROM HandsPlayers HP JOIN Hands H ON H.id=HP.handId"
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


def add_files(importer, root, copy_dir=None):
    if copy_dir is not None:
        copy_dir.mkdir()
    for index, path in enumerate(FIXTURES):
        site = "KingsClub" if "/KingsClub/" in path else "Merge" if "/Merge/" in path else "PokerStars"
        source = root / path
        if copy_dir is not None:
            source = Path(shutil.copyfile(source, copy_dir / f"reimport-{index}.txt"))
        if not importer.addImportFile(str(source), site):
            raise RuntimeError(f"Could not add fixture {index}")


def reimport_files(db, config, root, directory, imported):
    second = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    second.database = db
    try:
        add_files(second, root, directory / "reimport")
        result = second.runImport()
        if result[0] != 0 or result[1] != imported:
            raise RuntimeError("Duplicate pass did not reread all imported hands")
        return result[0], result[1]
    finally:
        second.database = None  # The benchmark still owns this connection.
        second.close()


def run(root, repeats):
    times = {key: [] for key in ("import", "rebuild", "research_cold", "research_warm", "hud")}
    counts = {key: [] for key in ("import", "research_cold", "research_warm", "hud", "rebuild")}
    snapshots, sizes, hand_counts, duplicates, reparsed = [], [], [], [], []
    for _ in range(repeats):
        with tempfile.TemporaryDirectory(prefix="fpdb-wave10-bench-") as directory:
            config = build_config(Path(directory), config_file=root / "HUD_config.xml.example")
            db = Database(config)
            db.recreate_tables()
            importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
            importer.database = db
            try:
                add_files(importer, root)
                result, elapsed, count = measure(db, importer.runImport)
                imported = result[0]
                times["import"].append(elapsed)
                counts["import"].append(count)
                hand_counts.append(imported)
                snapshots.append(snapshot(db))
                # A fresh importer and different paths force a real reread.
                inserted, reread = reimport_files(db, config, root, Path(directory), imported)
                duplicates.append(inserted)
                reparsed.append(reread)
                for i in range(6):
                    _, elapsed, count = measure(db, partial(run_draw_advantage_research, db, {}))
                    key = "research_cold" if i == 0 else "research_warm"
                    times[key].append(elapsed)
                    counts[key].append(count)
                _, elapsed, count = measure(db, partial(db.rebuild_cache, None, None, "HudCache"))
                times["rebuild"].append(elapsed)
                counts["rebuild"].append(count)
                if snapshot(db) != snapshots[-1]:
                    raise RuntimeError("Duplicate import or rebuild changed stored facts")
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
                    _, elapsed, count = measure(db, partial(db.get_stats_for_players, players, gametype))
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
        "reparsed_duplicates": reparsed,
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
