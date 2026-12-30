#!/usr/bin/env python3
"""Reproduce the iPoker result comparison in disposable SQLite databases."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import shutil
import subprocess  # nosec B404 - isolated local worker and Git
import sys
import tarfile
import tempfile
from contextlib import closing
from pathlib import Path

from audit_ipoker_results_1661 import audit, fingerprint, open_snapshot

ROOT = Path(__file__).resolve().parents[1]
BASELINE = "11d61a1d343d4d67189c0e8a8e3e8be4a3e035a3"
FIXTURES = (
    ("Flop/NLHE-USD-MTT-5r-201112.Sample.xml", "Hero", "657149000", 8, 11392, b"$113.92"),
    ("Stud/7-StudHi-USD-STT-5-201103.txt", "Player11", "699476041", 5, 1640, b"$16.40"),
)


def git(*args: str) -> bytes:
    executable = shutil.which("git")
    if executable is None:
        raise RuntimeError("Git is required")
    return subprocess.check_output([executable, "-C", str(ROOT), *args])  # nosec B603 - argument list, no shell


def evidence_for(case: tuple) -> tuple[bytes, dict]:
    filename, player, number, rank, prize, literal = case
    raw = (ROOT / "regression-test-files/tour/iPoker" / filename).read_bytes()
    # Independent assertions against the native header, not parser output.
    table = re.search(rb"<tablename>([^<]*)</tablename>", raw)
    if not table or not re.search(rb"\b" + number.encode() + rb"\b", table.group(1)):
        raise ValueError(f"Fixture tournament identity changed: {filename}")
    for token in (b"<place>" + str(rank).encode() + b"</place>", b"<win>" + literal + b"</win>",
                  b"<buyin>$5+$0.50</buyin>", b"<currency>USD</currency>",
                  b"<nickname>" + player.encode() + b"</nickname>"):
        if token not in raw:
            raise ValueError(f"Fixture evidence changed: {filename}")
    first = raw.split(b"</game>", 1)[0] + b"</game></session>"
    evidence = {"site": "iPoker", "tournament": number, "player": player, "entry_id": None,
                "rank": rank, "buyin": 500, "fee": 50, "entry_currency": "USD",
                "prize": prize, "prize_currency": "USD"}
    return first, evidence


def worker(directory: Path) -> None:
    if not (directory / ".audit-worker").is_file() or (directory / "snapshot.sqlite3").exists():
        raise ValueError("A fresh temporary audit directory is required")
    from fpdb_3_legacy.Configuration import Config
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.Importer import Importer

    config = Config(file=str(directory / "HUD_config.xml"))
    config.hhcs = {k: v for k, v in config.hhcs.items() if v.converter == "iPokerToFpdb"}
    params = config.get_db_parameters()
    params.update({"db-server": "sqlite", "db-backend": Database.SQLITE,
                   "db-databaseName": str(directory / "snapshot.sqlite3"), "db-path": ""})
    config.get_db_parameters = lambda: params
    settings = config.get_import_parameters()
    settings.update({"callFpdbHud": False, "cacheSessions": False})
    config.get_import_parameters = lambda: settings
    db = Database(config)
    try:
        db.recreate_tables()
    finally:
        db.disconnect()
    importer = Importer(None, {"testData": False, "threads": 1}, config, sql=None)
    importer.setCallHud(False)
    importer.set_progress_callbacks(lambda _: None, lambda _path, _count: None, lambda: None)
    importer.addImportFile(str(directory / "hand.xml"), "auto")
    try:
        result = importer.runImport()
    finally:
        importer.close()
    (directory / "import.json").write_text(json.dumps(list(result[:2])), encoding="utf8")


def run_case(source: Path, directory: Path, raw: bytes, evidence: dict) -> dict:
    from tools.make_demo_db import write_config

    directory.mkdir()
    (directory / ".audit-worker").touch()
    write_config(directory, ROOT / "HUD_config.xml.example")
    (directory / "hand.xml").write_bytes(raw)
    env = os.environ.copy()
    env.update({"PYTHONPATH": str(source), "FPDB_DATA_DIR": str(directory / "data"),
                "QT_QPA_PLATFORM": "offscreen"})
    process = subprocess.run(  # nosec B603 - fixed Python worker, no shell
        [sys.executable, str(Path(__file__).resolve()), "--worker", str(directory)],
        cwd=directory, env=env, capture_output=True, check=False,
    )
    if process.returncode or not (directory / "import.json").exists():
        return {"outcome": "unresolved", "reason": "worker_failed"}
    snapshot = directory / "snapshot.sqlite3"
    before = fingerprint(snapshot)
    with closing(open_snapshot(snapshot)) as connection:
        report = audit(connection, [evidence])
    if fingerprint(snapshot) != before:
        raise RuntimeError("Snapshot changed")
    return {"import": json.loads((directory / "import.json").read_text()), **report["findings"][0]}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", default=BASELINE)
    parser.add_argument("--current", default="HEAD")
    parser.add_argument("--worker", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        worker(args.worker)
        return
    sys.path.insert(0, str(ROOT))
    revisions = [git("rev-parse", "--verify", "--end-of-options", rev + "^{commit}").decode().strip()
                 for rev in (args.baseline, args.current)]
    report = {"revisions": revisions, "backend": "sqlite", "sqlite_version": __import__("sqlite3").sqlite_version,
              "scope": "first hand of each native session; no cache", "cases": []}
    with tempfile.TemporaryDirectory(prefix="fpdb-ipoker-audit-") as tmp:
        root = Path(tmp)
        sources = []
        for index, revision in enumerate(revisions):
            source = root / f"source-{index}"
            source.mkdir()
            with tarfile.open(fileobj=io.BytesIO(git("archive", revision, "fpdb_3_legacy"))) as archive:
                archive.extractall(source, filter="data")
            sources.append(source)
        for index, case in enumerate(FIXTURES):
            raw, evidence = evidence_for(case)
            results = [run_case(source, root / f"case-{index}-{version}", raw, evidence)
                       for version, source in enumerate(sources)]
            report["cases"].append({"fixture": case[0], "input_sha256": hashlib.sha256(raw).hexdigest(),
                                    "baseline": results[0], "current": results[1]})
    print(json.dumps(report, indent=2, sort_keys=True))
    if any(c[version]["outcome"] == "unresolved" for c in report["cases"] for version in ("baseline", "current")):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
