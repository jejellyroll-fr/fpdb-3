#!/usr/bin/env python3
"""Compare pinned FPDB revisions on isolated SQLite imports of repository fixtures.

The report contains seat numbers and amounts, never player names or raw histories.
No existing database or user configuration is opened.
"""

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
from decimal import Decimal
from pathlib import Path

import defusedxml.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
BASELINE = "11d61a1d343d4d67189c0e8a8e3e8be4a3e035a3"
FIXTURES = (
    "PLO-5max-EUR-2.00-4.00-201412.sb.oop.txt",
    "5-Card-PLO-6max-EUR-2.00-4.00-201611.raiseTo.txt",
    "PLO-5max-EUR-1.00-2.00-201611.post.both.txt",
)
NEGATIVE_CONTROL = "2025-NL-uncalled-bet.txt"
CONTROL_CONVERTERS = {"Winamax": "WinamaxToFpdb", "PokerStars": "PokerStarsToFpdb"}
METRICS = (
    "position", "common", "committed", "winnings", "totalProfit",
    "street0VPIChance", "street0VPI", "street0AggrChance", "street0Aggr",
    "raiseFirstInChance", "raisedFirstIn", "stealChance", "stealDone",
    "foldBbToStealChance", "foldedBbToSteal", "foldSbToStealChance", "foldedSbToSteal",
)
RATE_FIELDS = {
    "vpip": ("street0VPIChance", "street0VPI"),
    "pfr": ("street0AggrChance", "street0Aggr"),
    "rfi": ("raiseFirstInChance", "raisedFirstIn"),
    "steal": ("stealChance", "stealDone"),
    "sb_defence": ("foldSbToStealChance", "foldedSbToSteal"),
    "bb_defence": ("foldBbToStealChance", "foldedBbToSteal"),
}


def git(*args: str) -> bytes:
    executable = shutil.which("git")
    if executable is None:
        raise RuntimeError("Git is required")
    return subprocess.check_output([executable, "-C", str(ROOT), *args])  # nosec B603  # nosemgrep


def reorder(text: str) -> str:
    """Move out-of-position posts first, as in the #1591 synthetic control."""
    start = text.index("*** ANTE/BLINDS ***")
    end = text.index("Dealt to ", start)
    lines = text[start:end].splitlines(keepends=True)
    posts = lines[1:]
    return text[:start] + lines[0] + "".join(
        [line for line in posts if " out of position" in line]
        + [line for line in posts if " out of position" not in line]
    ) + text[end:]


def expected_posts(text: str) -> dict[str, int]:
    """Read the actual posted amounts from the source, in cents per seat."""
    seats = {name: seat for seat, name in re.findall(r"^Seat (\d+): (.*?) \(", text, re.MULTILINE)}
    amounts: dict[str, int] = {}
    for name, value in re.findall(r"^(.+?) posts (?:small|big) blind ([\d.]+)", text, re.MULTILINE):
        if name not in seats:
            raise ValueError("Unmatched source seat")
        cents = Decimal(value) * 100
        if cents != cents.to_integral_value():
            raise ValueError("Unsupported fractional cent")
        seat = seats[name]
        amounts[seat] = amounts.get(seat, 0) + int(cents)
    if not amounts:
        raise ValueError("No supported source posts")
    return amounts


def replay_matches(posts: dict[str, int], result: dict) -> bool | None:
    if result.get("outcome") != "imported" or result.get("replay_forced") is None:
        return None
    replay = {seat: int(Decimal(value) * 100) for seat, value in result["replay_forced"].items()
              if Decimal(value) != 0}
    return replay == {seat: value for seat, value in posts.items() if value}


def player_summary(result: dict, big_blind_cents: int) -> dict | None:
    """Keep denominators and missing values visible alongside currency and BB."""
    if result.get("outcome") != "imported":
        return None
    summary = {}
    for seat, player in result["players"].items():
        metrics = player["metrics"]
        rates = {}
        for name, (chance_key, done_key) in RATE_FIELDS.items():
            chance, done = metrics.get(chance_key), metrics.get(done_key)
            rate = str((Decimal(done) / Decimal(chance)).quantize(Decimal("0.0001"))) if chance and done is not None else None
            rates[name] = {"opportunities": chance, "actions": done, "fraction": rate}
        profit = metrics.get("totalProfit")
        summary[seat] = {"position": metrics.get("position"), "profit_cents": profit,
                         "profit_bb": str(Decimal(profit) / big_blind_cents) if profit is not None else None,
                         "rates": rates}
    return summary


def reconcile_cache(result: dict) -> dict | None:
    """Compare a single imported hand with its incremental HUD rows."""
    if result.get("outcome") != "imported" or "hud_cache" not in result:
        return None
    by_seat = {}
    for row in result["hud_cache"]:
        by_seat.setdefault(row["seat"], []).append(row)
    findings = {}
    for seat, player in result["players"].items():
        rows = by_seat.get(seat, [])
        if len(rows) != 1 or rows[0]["n"] != 1:
            findings[seat] = {"outcome": "unresolved", "rows": len(rows)}
            continue
        metrics = player["metrics"]
        raw_position = metrics.get("position")
        if isinstance(raw_position, str) and raw_position in "0123456789" and len(raw_position) == 1:
            raw_position = int(raw_position)
        position = {"B": "B", "S": "S", 0: "D", 1: "C", 2: "M", 3: "M", 4: "M",
                    5: "E", 6: "E", 7: "E", 8: "E", 9: "E"}.get(raw_position)
        differences = {key: [metrics[key], value] for key, value in rows[0]["metrics"].items()
                       if key in metrics and metrics[key] != value}
        if position is None or rows[0].get("position") != position:
            differences["cache_position"] = [position, rows[0].get("position")]
        findings[seat] = {"outcome": "different" if differences else "unchanged", "differences": differences}
    return findings


def worker_options() -> dict:
    options = json.loads(os.environ.get("FPDB_1662_WORKER_OPTIONS", "{}"))
    if options.get("site", "Winamax") not in CONTROL_CONVERTERS:
        raise ValueError("Unsupported audit control site")
    if set(options) - {"site", "database", "save_actions", "repeat", "rebuild", "native_declared"}:
        raise ValueError("Unsupported audit options")
    if "native_declared" in options and not isinstance(options["native_declared"], bool):
        raise ValueError("Invalid native declaration")
    server = options.get("database")
    if server is not None:
        required = {"db-server", "db-backend", "db-host", "db-port", "db-user", "db-password", "db-databaseName"}
        if not isinstance(server, dict) or set(server) != required:
            raise ValueError("Incomplete audit server configuration")
        port = server["db-port"]
        endpoint_valid = server["db-host"] == "127.0.0.1" and isinstance(port, int) and not isinstance(port, bool)
        identity_valid = (bool(re.fullmatch(r"w9_[0-9a-f]{16}", str(server["db-user"])))
                          and server["db-databaseName"] == server["db-user"])
        credentials_valid = isinstance(server["db-password"], str) and bool(server["db-password"])
        backend_valid = (server["db-server"], server["db-backend"]) in (("postgresql", 3), ("mysql", 2))
        if not (endpoint_valid and 1 <= port <= 65535 and identity_valid and credentials_valid and backend_valid):
            raise ValueError("Only disposable local parity servers are allowed")
    return options


def rebuild_cache(config) -> None:
    from fpdb_3_legacy.Database import Database

    db = Database(config)
    try:
        db.rebuild_cache(None, None, "HudCache")
    finally:
        db.disconnect()


def _add_worker_file(importer, directory, options):
    if options.get("native_declared"):
        from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind

        importer.addImportFile(
            str(directory / "hand.txt"), "auto",
            source_declaration=SourceDeclaration(options.get("site", "Winamax"), SourceKind.NATIVE),
        )
    else:
        importer.addImportFile(str(directory / "hand.txt"), "auto")


def worker(directory: Path) -> None:
    """Run only inside the child, whose data directory is set before imports."""
    if not (directory / ".fpdb-audit-worker").is_file() or (directory / "audit.sqlite3").exists():
        raise ValueError("Worker requires a fresh audit directory")
    from fpdb_3_legacy.Configuration import Config
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.Importer import Importer

    config = Config(file=str(directory / "HUD_config.xml"))
    # IdentifySite uses the built-in converter list, even for disabled sites.
    options = worker_options()
    converter = CONTROL_CONVERTERS[options.get("site", "Winamax")]
    config.hhcs = {name: hhc for name, hhc in config.hhcs.items() if hhc.converter == converter}
    params = config.get_db_parameters()
    if "database" in options:
        params = dict(options["database"])
        params.update({"db-path": "", "db-explicit-endpoint": True})
    else:
        params = {"db-server": "sqlite", "db-backend": Database.SQLITE,
                  "db-databaseName": str(directory / "audit.sqlite3"), "db-path": "",
                  "db-host": "localhost", "db-port": 0, "db-user": "", "db-password": ""}
    config.get_db_parameters = lambda: params
    settings = config.get_import_parameters()
    settings.update({"cacheSessions": True, "callFpdbHud": True, "saveActions": options.get("save_actions", True),
                     "dropHudCache": "don't drop", "dropIndexes": "don't drop"})
    config.get_import_parameters = lambda: settings
    db = Database(config)
    try:
        db.recreate_tables()
    finally:
        db.disconnect()
    def import_once():
        importer = Importer(None, {"testData": False, "threads": 1}, config, sql=None)
        importer.setCallHud(False)
        importer.set_progress_callbacks(lambda _: None, lambda _path, _count: None, lambda: None)
        _add_worker_file(importer, directory, options)
        try:
            return importer.runImport()
        finally:
            importer.close()

    def read_back(result):
        db = Database(config)
        try:
            return snapshot(db, config, result)
        finally:
            db.disconnect()

    result = import_once()
    output = read_back(result)
    if options.get("repeat"):
        repeated = import_once()
        output = {"first": output, "reconnected": read_back(repeated),
                  "first_counts": list(result[:5]), "repeat_counts": list(repeated[:5])}
        if options.get("rebuild"):
            rebuild_cache(config)
            output["rebuilt"] = read_back(repeated)
    (directory / "result.json").write_text(json.dumps(output), encoding="utf8")


def snapshot(db, config, result):
    from fpdb_3_legacy import Hand
    from fpdb_3_legacy.replay_render import build_replay_model

    cursor = db.get_cursor()
    cursor.execute("SELECT h.id,h.siteHandNo,g.siteId,g.category FROM Hands h "
                   "JOIN Gametypes g ON g.id=h.gametypeId")
    hands = cursor.fetchall()
    if len(hands) != 1:
        output = {"outcome": "missing_or_duplicate", "rows": len(hands), "import": list(result[:2])}
    else:
        hand_id, native_id, site, category = hands[0]
        cursor.execute("SELECT * FROM HandsPlayers WHERE 1=0")
        available = {column[0].lower() for column in cursor.description}
        fields = [name for name in METRICS if name.lower() in available]
        cursor.execute("SELECT hp.*,p.name AS audit_player_name FROM HandsPlayers hp "
                       "JOIN Players p ON p.id=hp.playerId WHERE hp.handId=(SELECT id FROM Hands) ORDER BY hp.seatNo")
        columns = [column[0].lower() for column in cursor.description]
        players = {}
        for row in cursor.fetchall():
            seat, name = row[columns.index("seatno")], row[columns.index("audit_player_name")]
            # Identity is verified across runs without publishing names.
            players[str(seat)] = {"identity": hashlib.sha256(name.encode()).hexdigest(),
                                  "metrics": {field: row[columns.index(field.lower())] for field in fields}}
        cursor.execute("SELECT hp.seatNo,ha.street,ha.actionNo,a.name,ha.amount,ha.raiseTo,ha.amountCalled "
                       "FROM HandsActions ha "
                       "JOIN HandsPlayers hp ON hp.handId=ha.handId AND hp.playerId=ha.playerId "
                       "JOIN Actions a ON a.id=ha.actionId WHERE ha.handId=(SELECT id FROM Hands) "
                       "ORDER BY ha.actionNo")
        actions = [list(row) for row in cursor.fetchall()]
        cursor.execute("SELECT hc.*,hp.seatNo AS audit_seat FROM HudCache hc "
                       "JOIN HandsPlayers hp ON hp.playerId=hc.playerId "
                       "JOIN Hands h ON h.id=hp.handId AND h.gametypeId=hc.gametypeId "
                       "WHERE hp.handId=(SELECT id FROM Hands)")
        cache_columns = [column[0].lower() for column in cursor.description]
        cache = []
        for row in cursor.fetchall():
            record = dict(zip(cache_columns, row, strict=True))
            cache.append({"seat": str(record["audit_seat"]), "style": record["stylekey"], "position": record["position"], "n": record["n"],
                          "metrics": {field: record[field.lower()] for field in fields
                                      if field != "position" and field.lower() in record}})
        cache.sort(key=lambda item: (item["seat"], item["style"]))
        replay = None
        if actions:
            hand = Hand.hand_factory(hand_id, config, db)
            model = build_replay_model(hand, info="")
            forced = [i for i, step in enumerate(model.steps) if step.action_street == "BLINDSANTES"]
            if forced:
                before, after = model.states[0], model.states[forced[-1]]
                replay = {str(seat): str(before.players[name].stack - after.players[name].stack)
                          for seat, name, *_ in hand.players if name in before.players and name in after.players}
        output = {"outcome": "imported", "site": site, "native_id": native_id,
                  "category": category, "players": players, "actions": actions, "replay_forced": replay,
                  "hud_cache": cache}
    return output


def compare(old: dict, new: dict) -> dict:
    """Compare only verified native identities and seats."""
    if old.get("outcome") != "imported" or new.get("outcome") != "imported":
        return {"outcome": "unresolved", "baseline": old.get("outcome"), "current": new.get("outcome")}
    if (old["site"], old["native_id"]) != (new["site"], new["native_id"]):
        return {"outcome": "unresolved", "reason": "identity_mismatch"}
    if {s: p["identity"] for s, p in old["players"].items()} != {
        s: p["identity"] for s, p in new["players"].items()
    }:
        return {"outcome": "unresolved", "reason": "seat_identity_mismatch"}
    differences = {}
    for seat, player in old["players"].items():
        a, b = player["metrics"], new["players"][seat]["metrics"]
        changes = {key: [a.get(key), b.get(key)] for key in a.keys() | b.keys() if a.get(key) != b.get(key)}
        if changes:
            differences[seat] = changes
    return {"outcome": "different" if differences or old["category"] != new["category"] or old["actions"] != new["actions"]
            or old["replay_forced"] != new["replay_forced"] else "unchanged",
            "category": [old["category"], new["category"]], "seat_differences": differences,
            "actions_differ": old["actions"] != new["actions"],
            "replay_forced": [old["replay_forced"], new["replay_forced"]]}


def run_worker(source: Path, directory: Path, text: str, *, options: dict | None = None) -> dict:
    from tools.make_demo_db import write_config

    directory.mkdir()
    (directory / ".fpdb-audit-worker").touch()
    config_path = write_config(directory, ROOT / "HUD_config.xml.example")
    tree = ET.parse(config_path)
    sites = tree.getroot().find("supported_sites")
    if sites is None:
        raise RuntimeError("Missing supported_sites in configuration template")
    # The older revision must not see parsers introduced later.
    site_name = (options or {}).get("site", "Winamax")
    for site in list(sites):
        if site.get("site_name") != site_name:
            sites.remove(site)
    tree.write(config_path, encoding="utf-8", xml_declaration=True)
    (directory / "hand.txt").write_text(text, encoding="utf8")
    env = os.environ.copy()
    env.update({"PYTHONPATH": str(source), "FPDB_DATA_DIR": str(directory / "data"),
                "QT_QPA_PLATFORM": "offscreen", "FPDB_1662_WORKER_OPTIONS": json.dumps(options or {})})
    process = subprocess.run(  # nosec B603  # nosemgrep
        [sys.executable, str(Path(__file__).resolve()), "--worker", str(directory)],  # nosemgrep
        cwd=directory, env=env, capture_output=True, check=False,
    )
    result_path = directory / "result.json"
    if process.returncode or not result_path.exists():
        return {"outcome": "worker_failed"}
    return json.loads(result_path.read_text(encoding="utf8"))


def comparison_counts(cases, comparison):
    return {
        cohort: {
            outcome: sum(c["cohort"] == cohort and c[comparison]["outcome"] == outcome for c in cases)
            for outcome in ("different", "unchanged", "unresolved")
        }
        for cohort in ("native", "synthetic")
    }


def audit_complete(cases):
    return all(
        case[comparison]["outcome"] != "unresolved"
        for case in cases
        for comparison in ("revisions_comparison", "parser_only_comparison")
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", default=BASELINE)
    parser.add_argument("--current", default="HEAD")
    parser.add_argument("--worker", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        worker(args.worker)
        return
    # Configuration is generated from the repository template only.
    sys.path.insert(0, str(ROOT))
    revisions = [git("rev-parse", "--verify", "--end-of-options", rev + "^{commit}").decode().strip()
                 for rev in (args.baseline, args.current)]
    report = {"revisions": revisions, "backend": "sqlite", "sqlite_version": __import__("sqlite3").sqlite_version,
              "scope": "repository fixtures; native first hand and synthetic reordered posts", "cases": []}
    with tempfile.TemporaryDirectory(prefix="fpdb-audit-1662-") as tmp:
        root = Path(tmp)
        sources = []
        for i, revision in enumerate(revisions):
            source = root / f"source-{i}"
            source.mkdir()
            archive = git("archive", revision, "fpdb_3_legacy")
            with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
                tar.extractall(source, filter="data")
            sources.append(source)
        # A third run isolates the old Winamax parser on the current codebase,
        # including the same Hand and DerivedStats implementations.
        hybrid = root / "source-parser-only"
        shutil.copytree(sources[1], hybrid)
        shutil.copyfile(sources[0] / "fpdb_3_legacy/WinamaxToFpdb.py",
                        hybrid / "fpdb_3_legacy/WinamaxToFpdb.py")
        for filename in FIXTURES:
            raw = (ROOT / "regression-test-files/cash/Winamax/Flop" / filename).read_text(encoding="utf8")
            raw = raw.split("\n\n")[0] + "\n"
            for cohort, text in (("native", raw), ("synthetic", reorder(raw))):
                results = []
                for i, source in enumerate([*sources, hybrid]):
                    directory = root / f"run-{len(report['cases'])}-{i}"
                    results.append(run_worker(source, directory, text))
                old, current, parser_only = results
                posts = expected_posts(text)
                stakes = re.search(r"\(([\d.]+)€/([\d.]+)€\)", text.splitlines()[0])
                if not stakes:
                    raise ValueError("Unsupported stakes")
                big_blind_cents = int(Decimal(stakes.group(2)) * 100)
                if big_blind_cents <= 0:
                    raise ValueError("Invalid big blind")
                report["cases"].append({
                    "fixture": filename, "cohort": cohort,
                    "input_sha256": hashlib.sha256(text.encode()).hexdigest(),
                    "expected_post_cents": posts,
                    "replay_matches_source": {
                        "baseline": replay_matches(posts, old),
                        "current": replay_matches(posts, current),
                        "baseline_parser_on_current": replay_matches(posts, parser_only),
                    },
                    "revisions_comparison": compare(old, current),
                    "parser_only_comparison": compare(parser_only, current),
                    "player_summary": {
                        "baseline_parser_on_current": player_summary(parser_only, big_blind_cents),
                        "current": player_summary(current, big_blind_cents),
                    },
                    "hud_cache_reconciliation": {
                        "baseline_parser_on_current": reconcile_cache(parser_only),
                        "current": reconcile_cache(current),
                    },
                })
        control = (ROOT / "regression-test-files/cash/Stars/Flop" / NEGATIVE_CONTROL).read_text(encoding="utf8")
        control = control.split("\n\n")[0] + "\n"
        control_current = run_worker(sources[1], root / "stars-current", control, options={"site": "PokerStars"})
        control_hybrid = run_worker(hybrid, root / "stars-hybrid", control, options={"site": "PokerStars"})
        report["negative_control"] = {"fixture": NEGATIVE_CONTROL, "input_sha256": hashlib.sha256(control.encode()).hexdigest(),
                                      "parser_only_comparison": compare(control_hybrid, control_current)}
    report["counts"] = comparison_counts(report["cases"], "parser_only_comparison")
    report["revision_counts"] = comparison_counts(report["cases"], "revisions_comparison")
    print(json.dumps(report, indent=2, sort_keys=True))
    if not audit_complete(report["cases"]) or report["negative_control"]["parser_only_comparison"]["outcome"] != "unchanged":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
