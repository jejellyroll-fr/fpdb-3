"""Profile 100 generated tournament hands, three imports per disposable database.

Run from the repository root with PYTHONPATH=. FPDB_DB_PROFILE=1
python tests/bench_tourney_import.py sqlite. PostgreSQL and MySQL require
the explicit loopback fpdb_cert environment used by the live tests.
The source is one tracked native-format hand with distinct generated IDs.
"""

import os
import platform
import resource
import statistics
import sys
import tempfile
import time
from pathlib import Path

from fpdb_3_legacy import db_profile
from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer
from tests.test_database_backend_integration import _connection, _reset_schema
from tools.make_demo_db import write_config

backend = sys.argv[1]
if backend not in ("sqlite", "postgresql", "mysql"):
    raise SystemExit("choose sqlite, postgresql, or mysql")
if os.environ.get("FPDB_DB_PROFILE") != "1":
    raise SystemExit("set FPDB_DB_PROFILE=1 to count SQL round trips")
with tempfile.TemporaryDirectory(prefix="fpdb-tourney-benchmark-") as temporary:
    root = Path(temporary)
    config_file = write_config(root, Path("HUD_config.xml.example"))
    config = Config(file=str(config_file))
    params = config.get_db_parameters()
    if backend != "sqlite":
        PREFIX = "FPDB_POSTGRES" if backend == "postgresql" else "FPDB_MYSQL"
        assert os.environ[f"{PREFIX}_DB"] == "fpdb_cert"
        assert os.environ[f"{PREFIX}_HOST"] == "127.0.0.1"
        params.update(
            {
                "db-server": backend,
                "db-backend": Database.PGSQL if backend == "postgresql" else Database.MYSQL_INNODB,
                "db-host": "127.0.0.1",
                "db-port": int(os.environ[f"{PREFIX}_PORT"]),
                "db-databaseName": "fpdb_cert",
                "db-name": "fpdb_cert",
                "db-user": os.environ[f"{PREFIX}_USER"],
                "db-password": os.environ[f"{PREFIX}_PASSWORD"],
                "db-path": "",
            }
        )
        if backend == "postgresql":
            for key in ("HOST", "PORT", "USER", "PASSWORD", "DATABASE"):
                os.environ[f"PG{key}"] = os.environ[f"{PREFIX}_{'DB' if key == 'DATABASE' else key}"]
    config.get_db_parameters = lambda: params
    source = Path("tests/fixtures/hands/pokerstars/holdem/tournament_pko.txt").read_text()
    history = root / "synthetic.txt"
    history.write_text(
        "\n\n".join(
            source.replace("222222222222", str(222222222222 + i)).replace("3333333333", str(3333333333 + i))
            for i in range(100)
        )
    )
    samples = []
    for _ in range(3):
        if backend != "sqlite":
            with _connection(backend) as connection:
                _reset_schema(connection, backend)
        db = Database(config)
        db.recreate_tables()
        db.disconnect()
        importer = Importer(None, {"testData": False, "threads": 1}, config, sql=None)
        importer.setCallHud(False)
        importer.set_progress_callbacks(lambda _total: None, lambda _path, _count: None, lambda: None)
        importer.addImportFile(str(history), "auto")
        profile = db_profile.get_profile()
        profile.reset()
        start = time.perf_counter()
        result = importer.runImport()
        elapsed = time.perf_counter() - start
        queries = profile.total.calls
        importer.close()
        assert result[0] == 100 and result[4] == 0, result
        samples.append((elapsed, queries))
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    print(
        backend,
        "hands=100",
        "seconds=",
        [round(x[0], 3) for x in samples],
        "median=",
        round(statistics.median(x[0] for x in samples), 3),
        "queries=",
        [x[1] for x in samples],
        "process_peak_rss_bytes=",
        rss if platform.system() == "Darwin" else rss * 1024,
    )
