"""Verify tournament rows survive backup and restore on the frozen candidate."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

if __package__:
    from tools import windows_candidate_recovery as recovery
else:
    import windows_candidate_recovery as recovery

FIXTURES = ("tournament_ko.txt", "tournament_pko.txt")
EXPECTED_TOURNEYS = {"12345678", "3333333333"}
EXPECTED_PLAYERS = {("12345678", "Player1"), ("12345678", "Player2"), ("12345678", "Player3"),
                    ("3333333333", "Hero"), ("3333333333", "Villain")}
EXPECTED_HANDS = {("2234567890", "12345678"), ("222222222222", "3333333333")}
EXPECTED_HAND_PLAYERS = {("2234567890", name) for name in ("Player1", "Player2", "Player3")} | {
    ("222222222222", name) for name in ("Hero", "Villain")
}


def _check_links(source: Path) -> int:
    with closing(sqlite3.connect(source)) as connection:
        ids = Counter(str(row[0]) for row in connection.execute("SELECT siteTourneyNo FROM Tourneys"))
        players = Counter((str(t), name) for t, name in connection.execute(
            "SELECT t.siteTourneyNo, p.name FROM TourneysPlayers tp JOIN Tourneys t ON t.id=tp.tourneyId "
            "JOIN Players p ON p.id=tp.playerId"
        ))
        hands = Counter((str(h), str(t)) for h, t in connection.execute(
            "SELECT h.siteHandNo, t.siteTourneyNo FROM Hands h JOIN Tourneys t ON t.id=h.tourneyId"
        ))
        hand_players = Counter((str(h), name) for h, name in connection.execute(
            "SELECT h.siteHandNo, p.name FROM HandsPlayers hp JOIN Hands h ON h.id=hp.handId "
            "JOIN Players p ON p.id=hp.playerId"
        ))
    if (ids != Counter(EXPECTED_TOURNEYS) or players != Counter(EXPECTED_PLAYERS)
            or hands != Counter(EXPECTED_HANDS) or hand_players != Counter(EXPECTED_HAND_PLAYERS)):
        raise AssertionError("tournament links differ")
    return len(players)


def run_tournaments(root: Path, fixtures: Path) -> dict:
    from fpdb_3_legacy.db_backup import backup_database, restore_backup, verify_backup
    from fpdb_3_legacy.Importer import Importer

    config, _params, source, first = recovery._create_profile(root, fixtures / FIXTURES[0])
    second = root / "second.txt"
    shutil.copyfile(fixtures / FIXTURES[1], second)
    for expected in ((2, 0), (0, 2)):
        importer = Importer(None, {"testData": False, "threads": 1}, config)
        try:
            for path in (first, second):
                if not importer.addImportFile(str(path), "PokerStars"):
                    raise AssertionError("tournament fixture not accepted")
            result = importer.runImport()
            if result[:2] != expected or result[2:5] != (0, 0, 0):
                raise AssertionError("tournament import counts differ")
        finally:
            importer.close()
    players = _check_links(source)
    reference = recovery._snapshot(source)
    backup = backup_database(source, root / "backups")
    target = root / "restored.sqlite3"
    for _ in range(2):
        restore_backup(backup.path, target)
        if _check_links(target) != players:
            raise AssertionError("restored tournament links differ")
        if recovery._snapshot(target) != reference:
            raise AssertionError("restored tournament rows differ")
    if verify_backup(backup.path).sha256 != backup.sha256 or recovery._snapshot(source) != reference:
        raise AssertionError("source or backup changed")
    return {"status": "passed", "tournaments": len(EXPECTED_TOURNEYS), "tournament_players": players,
            "hands": len(EXPECTED_HANDS), "duplicate_import": "passed", "double_restore": "passed", "integrity": "passed"}


def main() -> int:
    result_path = Path(os.environ["FPDB_CANDIDATE_TOURNAMENT_RESULT"])
    try:
        result = run_tournaments(Path(os.environ["FPDB_CANDIDATE_TOURNAMENT_ROOT"]),
                                 Path(os.environ["FPDB_CANDIDATE_TOURNAMENT_FIXTURES"]))
    except Exception as error:
        result = {"status": "failed", "error_type": type(error).__name__}
    result_path.write_text(json.dumps(result), encoding="utf-8")
    return 0 if result["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
