"""Verify explicit room attribution across mixed files and process restarts."""

import itertools
import json
import os
import subprocess
import sys
import tempfile
from contextlib import ExitStack
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.HandHistoryConverter import FpdbParseError
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from tests.helpers.analytics_golden import build_config
from tests.test_stars_room_boundaries_2163 import history

ROOT = Path(__file__).resolve().parents[1]
ENGINES = ["sqlite", *filter(None, os.environ.get("FPDB_ADMISSION_ENGINES", "").split(","))]
ROOMS = {"A": "MPLPoker", "B": "SupremaPoker", "C": "PokerBros", "D": "PokerMaster"}


def _sample(letter, number, tournament):
    text = history(ROOMS[letter], number)
    if letter == "B":
        text = text.replace(
            "Hold'em No Limit ($0.05/$0.10 USD) -",
            f"Tournament #{tournament}, $5.50+$0.50 USD Hold'em No Limit - Level I (10/20) -",
        )
    if letter == "D":
        text = text.replace("Hold'em No Limit", "5 Card Omaha Pot Limit")
        text = text.replace("[As Kc]", "[As Kc Qd Jh Ts]")
    return text


def _import(config, source):
    db = Database(config)
    importer = Importer(None, {"testData": False, "threads": 1}, config)
    importer.database.disconnect()
    importer.database = db
    try:
        assert importer.addImportFile(str(source))
        return importer.runImport()[:2]
    finally:
        importer.close()


def _worker():
    # Parameters travel over stdin and are never included in command lines or logs.
    request = json.load(sys.stdin)
    config = build_config(Path(request["directory"]), config_file=ROOT / "HUD_config.xml.example")
    config.get_db_parameters().update(request["parameters"])
    results = [_import(config, path) for path in request["paths"]]
    print("ROOM_RESULTS=" + json.dumps(results))


def _run_process(directory, parameters, paths):
    request = {"directory": str(directory), "parameters": parameters, "paths": [str(path) for path in paths]}
    completed = subprocess.run(  # nosec B603  # nosemgrep - fixed worker module
        [sys.executable, "-m", "tests.test_room_permutation_restart_2163", "--worker"],
        input=json.dumps(request), text=True, capture_output=True, cwd=ROOT, timeout=300, check=False,
    )
    assert completed.returncode == 0, "Isolated import worker failed"
    lines = [line for line in completed.stdout.splitlines() if line.startswith("ROOM_RESULTS=")]
    assert len(lines) == 1
    return json.loads(lines[0].removeprefix("ROOM_RESULTS="))


def _snapshot(config):
    db = Database(config)
    try:
        cursor = db.get_cursor()
        cursor.execute(
            "SELECT h.siteHandNo,s.name,g.category,ts.name FROM Hands h "
            "JOIN Gametypes g ON g.id=h.gametypeId JOIN Sites s ON s.id=g.siteId "
            "LEFT JOIN Tourneys t ON t.id=h.tourneyId LEFT JOIN TourneyTypes tt ON tt.id=t.tourneyTypeId "
            "LEFT JOIN Sites ts ON ts.id=tt.siteId ORDER BY h.siteHandNo"
        )
        hands = tuple(cursor.fetchall())
        cursor.execute(
            "SELECT h.siteHandNo,p.name,ps.name FROM HandsPlayers hp JOIN Hands h ON h.id=hp.handId "
            "JOIN Players p ON p.id=hp.playerId JOIN Sites ps ON ps.id=p.siteId "
            "ORDER BY h.siteHandNo,p.name,ps.name"
        )
        players = tuple(cursor.fetchall())
        cursor.execute("SELECT COUNT(*) FROM Tourneys")
        tournaments = cursor.fetchone()[0]
        cursor.execute(
            "SELECT COUNT(*) FROM HandsPlayers hp JOIN Hands h ON h.id=hp.handId "
            "JOIN Gametypes g ON g.id=h.gametypeId JOIN Players p ON p.id=hp.playerId "
            "WHERE p.siteId <> g.siteId"
        )
        assert cursor.fetchone()[0] == 0, "Player ownership differs from hand ownership"
        cursor.execute(
            "SELECT COUNT(*) FROM Hands h JOIN Gametypes g ON g.id=h.gametypeId "
            "LEFT JOIN Tourneys t ON t.id=h.tourneyId LEFT JOIN TourneyTypes tt ON tt.id=t.tourneyTypeId "
            "WHERE h.tourneyId IS NOT NULL AND (tt.id IS NULL OR tt.siteId <> g.siteId)"
        )
        assert cursor.fetchone()[0] == 0, "Tournament ownership differs from hand ownership"
        cursor.close()
        return hands, players, tournaments
    finally:
        db.disconnect()


def _semantic(snapshot, number):
    hands, players, _ = snapshot
    return (
        tuple(row[1:] for row in hands if int(row[0]) == number),
        tuple(row[1:] for row in players if int(row[0]) == number),
    )


def _permutations(write, split):
    jobs, repeat_texts, results, cases = [], [], [], []
    orders = [*itertools.permutations("ABC"), *itertools.permutations("ABD")]
    for case, order in enumerate(orders):
        numbers = {letter: 20000 + 10 * case + index for index, letter in enumerate(order)}
        texts = [_sample(letter, numbers[letter], 60000 + case) for letter in order]
        invalid = history("888Poker", 90000 + case).replace("Hold'em No Limit", "Unknown No Limit")
        texts.insert(case % 4, invalid)
        split_at = 1 + case % 3
        batches = [texts[:split_at], texts[split_at:]] if split else [texts]
        for index, batch in enumerate(batches):
            jobs.append(write(f"case-{case}-{index}", batch))
            results.append([sum(text != invalid for text in batch), 0])
        repeat_texts.append(texts)
        cases.append(numbers)
    return jobs, repeat_texts, results, cases


def test_rejection_clears_previous_room_before_next_hand(legacy_config):
    parser = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False)
    initial = (parser.sitename, parser.site_id)
    for letter in "ABCD":
        assert parser.processHand(_sample(letter, 10020, 500020)).sitename == ROOMS[letter]
        with pytest.raises(FpdbParseError):
            parser.processHand(history("888Poker", 90020).replace("Hold'em No Limit", "Unknown No Limit"))
        assert (parser.sitename, parser.site_id) == initial
        assert parser.processHand(history("PokerStars", 10021)).sitename == "PokerStars.COM"


@pytest.mark.parametrize("backend", ENGINES)
@pytest.mark.parametrize("split", [False, True], ids=["whole", "split"])
def test_room_permutations_split_rejections_and_restart(tmp_path, backend, split):
    if backend not in {"sqlite", "postgresql", "mariadb", "mysql"}:
        pytest.fail("Unsupported disposable backend")
    with ExitStack() as stack:
        config = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
        if backend != "sqlite":
            from tools.wave9_database_parity import _server

            folder = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-room-restart-"))
            params = stack.enter_context(_server(backend, Path(folder), os.environ.get("FPDB_ADMISSION_MYSQL_BINARY")))
            config.get_db_parameters().update(params)
        db = Database(config)
        try:
            db.recreate_tables()
        finally:
            db.disconnect()

        def write(name, samples):
            path = tmp_path / (name + ".txt")
            path.write_text("\n".join(samples), encoding="utf-8")
            return path

        # Isolated imports establish the persisted reference independently of
        # every mixed or split batch. IDs and tournament numbers differ only
        # to keep each case in the same disposable database.
        references = {letter: 10000 + index for index, letter in enumerate("ABCD")}
        isolated = [write(f"isolated-{letter}", [_sample(letter, number, number + 500000)])
                    for letter, number in references.items()]
        native = history("PokerStars", 10010)
        invalid = history("888Poker", 90000).replace("Hold'em No Limit", "Unknown No Limit")
        isolated.append(write("native-after-invalid", [invalid, native]))
        assert _run_process(tmp_path, config.get_db_parameters(), isolated) == [[1, 0]] * 5
        baseline = _snapshot(config)
        expected = {letter: _semantic(baseline, number) for letter, number in references.items()}
        assert _semantic(baseline, 10010) == (
            (("PokerStars.COM", "holdem", None),), (("Aster", "PokerStars.COM"), ("Beryl", "PokerStars.COM"))
        )
        for letter in references:
            category = "5_omahahi" if letter == "D" else "holdem"
            tourney_site = ROOMS[letter] if letter == "B" else None
            assert expected[letter] == (((ROOMS[letter], category, tourney_site),),
                                        (("Aster", ROOMS[letter]), ("Beryl", ROOMS[letter])))
        assert baseline[2] == 1

        jobs, repeat_texts, results, cases = _permutations(write, split)
        assert _run_process(tmp_path, config.get_db_parameters(), jobs) == results
        before_restart = _snapshot(config)
        assert len(before_restart[0]) == 41
        assert before_restart[2] == 13
        for numbers in cases:
            for letter, number in numbers.items():
                assert _semantic(before_restart, number) == expected[letter]

        # A genuinely new interpreter reopens the same database. Two new
        # filenames contain the cases and their hands in reverse order.
        repeats = [write(f"restart-reverse-{index}", [
            text for case in reversed(repeat_texts[start:start + 6]) for text in reversed(case)
        ]) for index, start in enumerate((6, 0))]
        assert _run_process(tmp_path, config.get_db_parameters(), repeats) == [[0, 18], [0, 18]]
        assert _snapshot(config) == before_restart

        # Reopen once more and put a valid native hand after an unsupported
        # hand in the same file. The rejection must not poison its identity.
        invalid = history("888Poker", 90099).replace("Hold'em No Limit", "Unknown No Limit")
        final = write("native-after-rejection-restart", [invalid, history("PokerStars", 10011)])
        assert _run_process(tmp_path, config.get_db_parameters(), [final]) == [[1, 0]]
        after = _snapshot(config)
        assert (len(after[0]), after[2]) == (42, 13)
        assert _semantic(after, 10011) == _semantic(before_restart, 10010)
        assert tuple(row for row in after[0] if int(row[0]) != 10011) == before_restart[0]
        assert tuple(row for row in after[1] if int(row[0]) != 10011) == before_restart[1]


if __name__ == "__main__" and sys.argv[1:] == ["--worker"]:
    _worker()
