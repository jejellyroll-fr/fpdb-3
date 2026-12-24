"""Benchmark TourneyTypes lookups on SQLite and opt-in disposable live servers.

Run from the repository root with PYTHONPATH=. python tests/bench_tourney_type_lookup.py.
The --live option resets the explicitly configured loopback fpdb_cert databases.
"""

import argparse
import json
import os
import platform
import re
import resource
import sqlite3
import statistics
import time
from contextlib import closing, contextmanager

from fpdb_3_legacy.SQL import Sql
from tests.test_database_backend_integration import _connection, _create_schema
from tests.test_tourney_type_identity import tournament
from tests.test_tourney_type_live_backends import LiveTournamentStore


@contextmanager
def connection_for(backend):
    if backend == "sqlite":
        with closing(sqlite3.connect(":memory:")) as connection:
            sql = Sql(db_server=backend).query
            for name in ("createSitesTable", "createTourneyTypesTable", "createTourneysTable"):
                connection.execute(sql[name])
            yield connection
    else:
        with _connection(backend) as connection:
            _create_schema(connection, backend)
            yield connection


def benchmark(backend):
    result = {"backend": backend, "measurements": []}
    with connection_for(backend) as connection:
        store = LiveTournamentStore(connection, backend)
        cursor = connection.cursor()
        cursor.execute(
            "INSERT INTO Sites(id, name, code) VALUES (%s, %s, %s)".replace("%s", store.sql.query["placeholder"]),
            (2, "Room", "RM"),
        )
        type_id = store.createOrUpdateTourneyType(tournament(101, 4200))
        insert = store.sql.query["insertTourneyType"]
        columns = [c.strip() for c in re.search(r"\((.*?)\)\s*values", insert, re.S).group(1).split(",")]
        placeholder = store.sql.query["placeholder"]
        cursor.execute("SELECT * FROM TourneyTypes WHERE id = %s".replace("%s", placeholder), (type_id,))
        row = dict(zip((item[0] for item in cursor.description), cursor.fetchone(), strict=True))
        base = [row[column] for column in columns]
        assert all(v is not None for v in base)
        buyin_index = columns.index("buyin") if "buyin" in columns else columns.index("buyIn")
        query = store.sql.query["getTourneyTypeId"].replace("%s", placeholder)
        legacy = query.replace(" IS NOT DISTINCT FROM ", " = ").replace(" <=> ", " = ").replace(" IS ", " = ")
        cursor.execute("SELECT sqlite_version()" if backend == "sqlite" else "SELECT version()")
        result["version"] = cursor.fetchone()[0]
        previous = 1
        for size in (100, 1000, 10000):
            rows = []
            for number in range(previous + 1, size + 1):
                row = base.copy()
                row[buyin_index] = 4200 + number
                rows.append(row)
            start = time.perf_counter()
            cursor.executemany(insert.replace("%s", placeholder), rows)
            connection.commit()
            insert_seconds = time.perf_counter() - start
            previous = size
            target = base.copy()
            target[buyin_index] = 4200 + size
            cursor.execute(query, target)
            expected = cursor.fetchone()
            assert expected
            explain = "EXPLAIN QUERY PLAN" if backend == "sqlite" else "EXPLAIN"
            plan_query = query.replace("SELECT id FROM TourneyTypes", f"{explain} SELECT id FROM TourneyTypes", 1)
            cursor.execute(plan_query, target)
            plan = [str(row) for row in cursor.fetchall()]
            measurements = {}
            for label, statement in (("legacy", legacy), ("null_safe", query)):
                samples = []
                for _ in range(5):
                    start = time.perf_counter()
                    for _ in range(20):
                        cursor.execute(statement, target)
                        assert cursor.fetchone() == expected
                    samples.append((time.perf_counter() - start) * 1000 / 20)
                measurements[label] = {
                    "median_ms": round(statistics.median(samples), 3),
                    "min_ms": round(min(samples), 3),
                    "max_ms": round(max(samples), 3),
                    "queries": 100,
                }
            result["measurements"].append(
                {
                    "rows": size,
                    "insert_seconds": round(insert_seconds, 3),
                    "plan": plan,
                    "lookup": measurements,
                }
            )
        cursor.close()
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    result["process_peak_rss_bytes"] = rss if platform.system() == "Darwin" else rss * 1024
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="reset the disposable loopback fpdb_cert databases")
    args = parser.parse_args()
    backends = ["sqlite"]
    if args.live:
        for prefix in ("FPDB_POSTGRES", "FPDB_MYSQL"):
            if os.environ.get(f"{prefix}_DB") != "fpdb_cert" or os.environ.get(f"{prefix}_HOST") != "127.0.0.1":
                parser.error(f"{prefix} must identify the loopback-only fpdb_cert database")
        backends.extend(("postgresql", "mysql"))
    for backend in backends:
        print(json.dumps(benchmark(backend)), flush=True)
