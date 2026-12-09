"""Replay a multi-table session against a SQLite database and measure what the database layer does (#969).

    python tools/sqlite_endurance.py --tables 24 --hands-per-hour 80 --duration 120 --prefill-hands 1000000
    python tools/sqlite_endurance.py --tables 6 --duration 30 --workdir /path/in/a/synced/folder
    python tools/sqlite_endurance.py --tables 24 --hud-connections shared --json run.json

What it models, with the same connection settings as the application (WAL, ``synchronous=NORMAL``,
``busy_timeout`` 60 s, default ``wal_autocheckpoint``):

* the **importer**: one connection that takes whatever hands arrived, writes them in one
  transaction (Hands, HandsPlayers and an upsert into a HudCache) and commits;
* the **HUD**: reader threads that, once a hand is committed, read the statistics of its six
  players, on their own connection each (``--hud-connections separate``, what the application does)
  or through the importer's connection under a lock (``shared``);
* **arrivals**: each table is a Poisson stream of ``--hands-per-hour`` hands, sped up by ``--speedup``,
  with optional synchronized bursts (every table finishing a hand at the same instant);
* a periodic **backup** through ``fpdb_3_legacy.db_backup``, so backups are measured under load.

What it does **not** model is parsing, derived statistics, equity and Qt: the numbers are the cost of the
database layer alone, on this machine, with this synthetic data. They are evidence for or against a
hypothesis, not a promise about the application. ``--workdir`` decides where the file lives, which is how
the hypothesis that a synchronized folder hurts is tested: run the same command twice, once local and
once there, and compare. The report records where the file was (``db_health.path_category``).

After the run, with nothing writing, it checks what must hold whatever the speed: every submitted hand is
in the database exactly once, the cache totals add up, and ``integrity_check`` passes. A failure of those is
an error (exit 1). Missing a latency goal is only reported (exit 0): the goals below are provisional targets from
the issue, not measured capabilities.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import math
import queue
import random
import sqlite3
import sys
import tempfile
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterator

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:  # run by path, the package is not importable from tools/
    sys.path.insert(0, str(REPO))

from fpdb_3_legacy.database_connection import SQLITE_SYNCHRONOUS_PRAGMA  # noqa: E402  # pylint: disable=wrong-import-position

# Backups under load and the report's runtime/location come from db_backup and db_health, which arrive
# with their own changes; a run does without them rather than depending on the order they merge in.
db_backup: Any
db_health: Any
try:
    from fpdb_3_legacy import db_backup, db_health
except ImportError:
    db_backup = db_health = None

PLAYERS_PER_HAND = 6
PLAYER_POOL = 5000
GAMETYPES = 6
BATCH_LIMIT = 50  # hands one import transaction takes at most, as one hand-history file would
GOAL_IMPORT_P95_S = 0.5
GOAL_HUD_P95_S = 1.0

SCHEMA = (
    "CREATE TABLE Hands (id INTEGER PRIMARY KEY, tableId INT, seq INT, body TEXT)",
    "CREATE UNIQUE INDEX Hands_table_seq ON Hands (tableId, seq)",
    "CREATE TABLE HandsPlayers (id INTEGER PRIMARY KEY, handId INT, playerId INT, won INT)",
    "CREATE INDEX HandsPlayers_hand ON HandsPlayers (handId)",
    "CREATE INDEX HandsPlayers_player ON HandsPlayers (playerId)",
    "CREATE TABLE HudCache (id INTEGER PRIMARY KEY, gametypeId INT, playerId INT, hands INT, won INT)",
    "CREATE UNIQUE INDEX HudCache_key ON HudCache (gametypeId, playerId)",
)
INSERT_HAND = "INSERT INTO Hands (tableId, seq, body) VALUES (?, ?, ?)"
INSERT_PLAYER = "INSERT INTO HandsPlayers (handId, playerId, won) VALUES (?, ?, ?)"
UPSERT_CACHE = (
    "INSERT INTO HudCache (gametypeId, playerId, hands, won) VALUES (?, ?, 1, ?) "
    "ON CONFLICT (gametypeId, playerId) DO UPDATE SET hands = hands + 1, won = won + excluded.won"
)
HUD_CACHE = "SELECT hands, won FROM HudCache WHERE gametypeId = ? AND playerId = ?"
HUD_HISTORY = "SELECT count(*), coalesce(sum(won), 0) FROM HandsPlayers WHERE playerId = ?"


@dataclass
class Config:  # pylint: disable=too-many-instance-attributes
    tables: int = 6
    hands_per_hour: float = 80.0
    speedup: float = 60.0
    duration: float = 10.0
    prefill_hands: int = 10_000
    hud_threads: int = 2
    hud_connections: str = "separate"
    burst_every: float = 0.0
    backup_every: float = 0.0
    seed: int = 1
    workdir: str | None = None


@dataclass
class Hand:
    table: int
    seq: int
    arrived: float
    committed: float = 0.0
    hand_id: int = 0


def connect(path: Path) -> sqlite3.Connection:
    """A connection set up like the application's main one."""
    connection = sqlite3.connect(path, timeout=60.0, isolation_level=None, check_same_thread=False)
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute(SQLITE_SYNCHRONOUS_PRAGMA)
    connection.execute("PRAGMA busy_timeout=60000")
    connection.execute("PRAGMA temp_store=2")
    connection.execute("PRAGMA cache_size=10000")
    return connection


def percentile(values: list[float], fraction: float) -> float | None:
    """Nearest-rank percentile; ``None`` for no data."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(fraction * len(ordered)))
    return ordered[rank - 1]


def summarise(values: list[float]) -> dict[str, float | int | None]:
    return {
        "count": len(values),
        "p50": percentile(values, 0.50),
        "p95": percentile(values, 0.95),
        "p99": percentile(values, 0.99),
        "max": max(values) if values else None,
    }


def make_rng(seed: int) -> random.Random:
    """Repeatable load shapes: a seeded generator, which is the point here and has nothing to do with security."""
    return random.Random(seed)  # nosec B311


def prefill(path: Path, hands: int, rng: random.Random) -> None:
    """A database that already holds ``hands`` hands, so indexes and the file have their size."""
    connection = connect(path)
    try:
        for statement in SCHEMA:
            connection.execute(statement)
        step = 20_000
        done = 0
        while done < hands:
            count = min(step, hands - done)
            connection.execute("BEGIN")
            for number in range(done, done + count):
                hand_id = connection.execute(INSERT_HAND, (-1, number, "p" * 80)).lastrowid
                rows = [(hand_id, rng.randrange(PLAYER_POOL), rng.randrange(2)) for _ in range(PLAYERS_PER_HAND)]
                connection.executemany(INSERT_PLAYER, rows)
                connection.executemany(UPSERT_CACHE, [(rng.randrange(GAMETYPES), p, w) for _h, p, w in rows])
            connection.execute("COMMIT")
            done += count
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        connection.close()


def arrival_schedule(config: Config, rng: random.Random) -> list[tuple[float, int]]:
    """``(offset in seconds, table)`` for every hand of the run, sorted."""
    rate = config.hands_per_hour * config.speedup / 3600.0
    events: list[tuple[float, int]] = []
    if rate > 0:
        for table in range(config.tables):
            at = rng.expovariate(rate)
            while at < config.duration:
                events.append((at, table))
                at += rng.expovariate(rate)
    if config.burst_every > 0:
        at = config.burst_every
        while at < config.duration:
            events.extend((at, table) for table in range(config.tables))
            at += config.burst_every
    events.sort()
    return events


class Run:  # pylint: disable=too-many-instance-attributes
    """The state of one run: queues, measurements and the stop flags the threads share."""

    def __init__(self, config: Config, path: Path) -> None:
        self.config = config
        self.path = path
        self.to_import: queue.Queue[Hand | None] = queue.Queue()
        self.to_hud: queue.Queue[Hand | None] = queue.Queue()
        self.import_latency: list[float] = []
        self.hud_latency: list[float] = []
        self.lock_wait: list[float] = []
        self.batch_sizes: list[int] = []
        self.samples: list[tuple[float, int, int, int]] = []  # time, backlog, wal bytes, db bytes
        self.backups: list[float] = []
        self.errors: list[str] = []
        self.submitted = 0
        self.generation_ended = 0.0
        self.sampling = threading.Event()
        self.shared_lock = threading.Lock()
        self.shared: sqlite3.Connection | None = None
        self.started = time.perf_counter()
        self._mutex = threading.Lock()

    def fail(self, where: str, error: BaseException) -> None:
        with self._mutex:
            self.errors.append(f"{where}: {type(error).__name__}: {error}")

    def now(self) -> float:
        return time.perf_counter()


def generator(run: Run, schedule: list[tuple[float, int]]) -> None:
    sequence = [0] * run.config.tables
    try:
        for offset, table in schedule:
            delay = run.started + offset - run.now()
            if delay > 0:
                time.sleep(delay)
            run.to_import.put(Hand(table, sequence[table], run.now()))
            sequence[table] += 1
            run.submitted += 1
    except BaseException as error:  # noqa: BLE001 - reported in the result
        run.fail("generator", error)
    finally:
        run.generation_ended = run.now()
        run.to_import.put(None)


def importer(run: Run, rng: random.Random) -> None:
    connection: sqlite3.Connection | None = None
    try:
        connection = run.shared if run.config.hud_connections == "shared" else connect(run.path)
        if connection is None:
            msg = "no shared connection was opened"
            raise RuntimeError(msg)  # noqa: TRY301
        finished = False
        while not finished:
            first = run.to_import.get()
            if first is None:
                break
            batch = [first]
            while len(batch) < BATCH_LIMIT:
                try:
                    item = run.to_import.get_nowait()
                except queue.Empty:
                    break
                if item is None:
                    finished = True
                    break
                batch.append(item)
            _write_batch(run, connection, batch, rng)
    except BaseException as error:  # noqa: BLE001 - reported in the result
        run.fail("importer", error)
    finally:
        for _ in range(max(1, run.config.hud_threads)):
            run.to_hud.put(None)
        if connection is not None and connection is not run.shared:
            connection.close()


def _write_batch(run: Run, connection: sqlite3.Connection, batch: list[Hand], rng: random.Random) -> None:
    guard = run.shared_lock if run.config.hud_connections == "shared" else contextlib.nullcontext()
    waited = run.now()
    with guard:
        connection.execute("BEGIN IMMEDIATE")
        run.lock_wait.append(run.now() - waited)
        try:
            for hand in batch:
                hand.hand_id = connection.execute(INSERT_HAND, (hand.table, hand.seq, "h" * 80)).lastrowid or 0
                rows = [(hand.hand_id, rng.randrange(PLAYER_POOL), rng.randrange(2)) for _ in range(PLAYERS_PER_HAND)]
                connection.executemany(INSERT_PLAYER, rows)
                connection.executemany(UPSERT_CACHE, [(rng.randrange(GAMETYPES), p, w) for _h, p, w in rows])
            connection.execute("COMMIT")
        except BaseException:
            connection.execute("ROLLBACK")
            raise
    committed = run.now()
    run.batch_sizes.append(len(batch))
    for hand in batch:
        hand.committed = committed
        run.import_latency.append(committed - hand.arrived)
        run.to_hud.put(hand)


def hud_reader(run: Run, rng: random.Random) -> None:
    shared = run.config.hud_connections == "shared"
    connection: sqlite3.Connection | None = None
    try:
        connection = run.shared if shared else connect(run.path)
        if connection is None:
            msg = "no shared connection was opened"
            raise RuntimeError(msg)  # noqa: TRY301
        while True:
            hand = run.to_hud.get()
            if hand is None:
                break
            players = [rng.randrange(PLAYER_POOL) for _ in range(PLAYERS_PER_HAND)]
            guard = run.shared_lock if shared else contextlib.nullcontext()
            with guard:
                for player in players:
                    connection.execute(HUD_CACHE, (rng.randrange(GAMETYPES), player)).fetchall()
                    connection.execute(HUD_HISTORY, (player,)).fetchall()
            run.hud_latency.append(run.now() - hand.arrived)
    except BaseException as error:  # noqa: BLE001 - reported in the result
        run.fail("hud", error)
    finally:
        if connection is not None and not shared:
            connection.close()


def sampler(run: Run) -> None:
    wal = Path(str(run.path) + "-wal")
    while not run.sampling.wait(0.5):
        with contextlib.suppress(OSError):
            run.samples.append(
                (
                    run.now() - run.started,
                    run.to_import.qsize() + run.to_hud.qsize(),
                    wal.stat().st_size if wal.exists() else 0,
                    run.path.stat().st_size,
                )
            )


def backup_loop(run: Run, directory: Path) -> None:
    while not run.sampling.wait(run.config.backup_every):
        began = run.now()
        try:
            db_backup.backup_database(run.path, directory, keep=1, quick=True)
        except Exception as error:  # noqa: BLE001 - a failed backup is a finding
            run.fail("backup", error)
            continue
        run.backups.append(run.now() - began)


def verify(path: Path, prefilled: int, submitted: int) -> dict[str, Any]:
    """What must hold whatever the speed, checked with nothing writing."""
    connection = sqlite3.connect(path)
    try:
        hands = connection.execute("SELECT count(*) FROM Hands").fetchone()[0]
        distinct = connection.execute(
            "SELECT count(DISTINCT tableId * 1000003 + seq) FROM Hands WHERE tableId >= 0"
        ).fetchone()[0]
        players = connection.execute("SELECT count(*) FROM HandsPlayers").fetchone()[0]
        cached = connection.execute("SELECT coalesce(sum(hands), 0) FROM HudCache").fetchone()[0]
        cached_won = connection.execute("SELECT coalesce(sum(won), 0) FROM HudCache").fetchone()[0]
        players_won = connection.execute("SELECT coalesce(sum(won), 0) FROM HandsPlayers").fetchone()[0]
        integrity = [r[0] for r in connection.execute("PRAGMA integrity_check")]
    finally:
        connection.close()
    expected = prefilled + submitted
    return {
        "hands": hands,
        "expected_hands": expected,
        "no_hand_lost": hands == expected,
        "no_hand_duplicated": distinct == submitted,
        "players_consistent": players == expected * PLAYERS_PER_HAND,
        "cache_consistent": cached == expected * PLAYERS_PER_HAND and cached_won == players_won,
        "integrity_check": "ok" if integrity == ["ok"] else integrity[:5],
    }


def backlog_trend(samples: list[tuple[float, int, int, int]]) -> float:
    """Least-squares slope of the backlog, in hands per second; 0 with too few samples."""
    if len(samples) < 4:
        return 0.0
    mean_t = sum(s[0] for s in samples) / len(samples)
    mean_q = sum(s[1] for s in samples) / len(samples)
    spread = sum((s[0] - mean_t) ** 2 for s in samples)
    return sum((s[0] - mean_t) * (s[1] - mean_q) for s in samples) / spread if spread else 0.0


@contextlib.contextmanager
def scratch_directory(config: Config) -> Iterator[Path]:
    """A folder for the run: under ``--workdir`` when given (and kept), else a temporary one."""
    if config.workdir:
        base = Path(config.workdir)
        base.mkdir(parents=True, exist_ok=True)
        yield Path(tempfile.mkdtemp(prefix="fpdb-endurance-", dir=base))
    else:
        with tempfile.TemporaryDirectory(prefix="fpdb-endurance-") as name:
            yield Path(name)


def run_threads(run: Run, schedule: list[tuple[float, int]], directory: Path) -> float:
    """Start every worker, play the schedule, wait for the queues to drain; return the time they did."""
    config = run.config
    threads = [threading.Thread(target=sampler, args=(run,), name="sampler")]
    threads += [
        threading.Thread(target=hud_reader, args=(run, make_rng(config.seed + 10 + n)), name=f"hud-{n}")
        for n in range(max(1, config.hud_threads))
    ]
    threads.append(threading.Thread(target=importer, args=(run, make_rng(config.seed + 5)), name="importer"))
    if config.backup_every > 0:
        if db_backup is None:
            msg = "--backup-every needs fpdb_3_legacy.db_backup"
            raise SystemExit(msg)
        threads.append(threading.Thread(target=backup_loop, args=(run, directory / "backups"), name="backup"))
    generating = threading.Thread(target=generator, args=(run, schedule), name="generator")
    run.started = run.now()
    for thread in threads:
        thread.start()
    generating.start()
    generating.join()
    background = {"sampler", "backup"}
    for thread in threads:
        if thread.name not in background:
            thread.join()
    drained = run.now()
    run.sampling.set()
    for thread in threads:
        if thread.name in background:
            thread.join()
    return drained


def build_report(run: Run, drained: float, grown: int) -> dict[str, Any]:
    config = run.config
    elapsed = drained - run.started
    arrivals_end = run.generation_ended - run.started
    report = {
        "config": asdict(config),
        "runtime": db_health.runtime_report() if db_health else {"sqlite_version": sqlite3.sqlite_version},
        "location": db_health.path_category(run.path) if db_health else {"category": "not determined"},
        "submitted_hands": run.submitted,
        "seconds": round(elapsed, 3),
        "drain_seconds": round(drained - run.generation_ended, 3),
        "throughput_hands_per_s": round(run.submitted / elapsed, 2) if elapsed else None,
        "effective_arrival_hands_per_s": round(config.tables * config.hands_per_hour * config.speedup / 3600.0, 2),
        "import_latency_s": summarise(run.import_latency),
        "hud_latency_s": summarise(run.hud_latency),
        "transaction_lock_wait_s": summarise(run.lock_wait),
        "batch_size": summarise([float(n) for n in run.batch_sizes]),
        "backlog_max": max((s[1] for s in run.samples), default=0),
        "backlog_slope_per_s": round(backlog_trend(run.samples), 3),
        "backlog_at_end_of_arrivals": max((s[1] for s in run.samples if s[0] >= arrivals_end - 1.0), default=0),
        "wal_bytes_peak": max((s[2] for s in run.samples), default=0),
        "db_bytes_growth": grown,
        "backups": summarise(run.backups),
        "errors": run.errors,
        "checks": verify(run.path, config.prefill_hands, run.submitted),
    }
    report["verdict"] = verdict(report)
    return report


def execute(config: Config) -> dict[str, Any]:
    """Run once and return the report."""
    with scratch_directory(config) as directory:
        path = directory / "endurance.db"
        prefill(path, config.prefill_hands, make_rng(config.seed))
        schedule = arrival_schedule(config, make_rng(config.seed))
        before = path.stat().st_size
        run = Run(config, path)
        if config.hud_connections == "shared":
            run.shared = connect(path)
        try:
            drained = run_threads(run, schedule, directory)
        finally:
            if run.shared is not None:
                run.shared.close()
        return build_report(run, drained, path.stat().st_size - before)


def verdict(report: dict[str, Any]) -> dict[str, Any]:
    checks = report["checks"]
    correct = (
        not report["errors"]
        and checks["no_hand_lost"]
        and checks["no_hand_duplicated"]
        and checks["players_consistent"]
        and checks["cache_consistent"]
        and checks["integrity_check"] == "ok"
    )
    import_p95 = report["import_latency_s"]["p95"]
    hud_p95 = report["hud_latency_s"]["p95"]
    return {
        "correct": correct,
        "import_p95_within_goal": import_p95 is not None and import_p95 <= GOAL_IMPORT_P95_S,
        "hud_p95_within_goal": hud_p95 is not None and hud_p95 <= GOAL_HUD_P95_S,
        "backlog_not_growing": report["backlog_slope_per_s"] <= 0.1
        and report["backlog_at_end_of_arrivals"] <= report["config"]["tables"] * 2,
        "note": (
            f"Goals are the provisional targets of the issue (import p95 <= {GOAL_IMPORT_P95_S} s, HUD refresh p95 <= "
            f"{GOAL_HUD_P95_S} s), for the database layer only. Missing one is a finding, not a failure."
        ),
    }


def render(report: dict[str, Any]) -> str:
    def line(name: str, summary: dict[str, Any]) -> str:
        if not summary["count"]:
            return f"  {name:<22} no data"
        return (
            f"  {name:<22} n={summary['count']:<6} p50={summary['p50']:.4f}  p95={summary['p95']:.4f}  "
            f"p99={summary['p99']:.4f}  max={summary['max']:.4f}"
        )

    config = report["config"]
    lines = [
        f"SQLite endurance: {config['tables']} tables x {config['hands_per_hour']:g} hands/hour, "
        f"speedup {config['speedup']:g} ({report['effective_arrival_hands_per_s']} hands/s), "
        f"{config['prefill_hands']} hands already stored",
        f"  location: {report['location']['category']}; SQLite {report['runtime']['sqlite_version']}; "
        f"HUD connections: {config['hud_connections']}",
        f"  {report['submitted_hands']} hands in {report['seconds']} s, drained {report['drain_seconds']} s after the "
        f"last arrival; backlog max {report['backlog_max']}, slope {report['backlog_slope_per_s']}/s; "
        f"WAL peak {report['wal_bytes_peak']} bytes",
        line("import latency (s)", report["import_latency_s"]),
        line("HUD end-to-end (s)", report["hud_latency_s"]),
        line("txn lock wait (s)", report["transaction_lock_wait_s"]),
        line("backup duration (s)", report["backups"]),
    ]
    checks = report["checks"]
    lines.append(
        f"  checks: lost={not checks['no_hand_lost']} duplicated={not checks['no_hand_duplicated']} "
        f"integrity={checks['integrity_check']}"
    )
    lines.extend(f"  ERROR {error}" for error in report["errors"])
    lines.append(f"  verdict: {json.dumps({k: v for k, v in report['verdict'].items() if k != 'note'})}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--tables", type=int, default=6)
    parser.add_argument("--hands-per-hour", type=float, default=80.0)
    parser.add_argument(
        "--speedup", type=float, default=60.0, help="multiply the arrival rate (default 60: a minute is a second)"
    )
    parser.add_argument("--duration", type=float, default=10.0, help="seconds of arrivals")
    parser.add_argument("--prefill-hands", type=int, default=10_000)
    parser.add_argument("--hud-threads", type=int, default=2)
    parser.add_argument("--hud-connections", choices=("separate", "shared"), default="separate")
    parser.add_argument(
        "--burst-every", type=float, default=0.0, help="every N seconds all tables finish a hand at once"
    )
    parser.add_argument(
        "--backup-every", type=float, default=0.0, help="back the database up every N seconds under load"
    )
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--workdir", help="where the database lives (default: a temporary folder)")
    parser.add_argument("--json", dest="json_out")
    arguments = parser.parse_args(argv)
    config = Config(
        tables=arguments.tables,
        hands_per_hour=arguments.hands_per_hour,
        speedup=arguments.speedup,
        duration=arguments.duration,
        prefill_hands=arguments.prefill_hands,
        hud_threads=arguments.hud_threads,
        hud_connections=arguments.hud_connections,
        burst_every=arguments.burst_every,
        backup_every=arguments.backup_every,
        seed=arguments.seed,
        workdir=arguments.workdir,
    )
    report = execute(config)
    print(render(report))
    if arguments.json_out:
        Path(arguments.json_out).write_text(json.dumps(report, indent=2), encoding="utf-8")
    return 0 if report["verdict"]["correct"] else 1


if __name__ == "__main__":
    sys.exit(main())
