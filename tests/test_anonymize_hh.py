"""tools/anonymize_hh.py renames real players in hand histories without changing anything else (#735)."""

from __future__ import annotations

import io
import json
import runpy
import shutil
import sys
from contextlib import redirect_stdout
from pathlib import Path

import pytest

from tools import anonymize_hh

ROOT = Path(__file__).resolve().parents[1]
UNIBET = ROOT / "tests" / "fixtures" / "hands" / "unibet"
HANDS = UNIBET / "manual_export_power_spin_025_2026.txt"
SUMMARIES = ROOT / "tests" / "fixtures" / "summaries" / "unibet" / "manual_export_power_spin_025_2026.txt"
CASH = UNIBET / "automatic_plo_cash_2026.txt"
WINAMAX_SUMMARY = ROOT / "regression-test-files" / "summaries" / "Winamax" / "NLHE-EUR-Expresso-1-202604.lottery.txt"
POKERSTARS_SUMMARY = ROOT / "regression-test-files" / "summaries" / "Stars" / "6+Holdem-3max-STT-USD-1.00-201907.txt"
# The fixtures are anonymised already; a token of their own makes them "real".
REAL_TOKEN = "deadbeefdeadbeef"
FAKE_TOKEN = "0000000000000001"


def _seat_names(text: str) -> set[str]:
    names = set()
    for line in text.splitlines():
        if line.startswith("Seat ") and " (" in line:
            names.add(line.split(": ", 1)[1].split(" (", 1)[0].split("[", 1)[0])
    return names


def _sitting_out_names(text: str) -> set[str]:
    return {
        line.split(": ", 1)[1].split(" (", 1)[0].split("[", 1)[0]
        for line in text.splitlines()
        if line.startswith("Seat ") and "(sitting out)" in line
    }


def test_direct_script_bootstraps_repository_imports(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        sys,
        "path",
        [entry for entry in sys.path if Path(entry or ".").resolve() != ROOT],
    )
    monkeypatch.setattr(sys, "argv", [str(ROOT / "tools" / "anonymize_hh.py"), "--help"])
    output = io.StringIO()
    app_modules = {
        name: module
        for name, module in sys.modules.items()
        if name == "fpdb_3_legacy" or name.startswith("fpdb_3_legacy.")
    }
    for name in app_modules:
        sys.modules.pop(name)

    try:
        with redirect_stdout(output), pytest.raises(SystemExit) as exit_info:
            runpy.run_path(str(ROOT / "tools" / "anonymize_hh.py"), run_name="__main__")
    finally:
        for name in tuple(sys.modules):
            if name == "fpdb_3_legacy" or name.startswith("fpdb_3_legacy."):
                sys.modules.pop(name)
        sys.modules.update(app_modules)

    assert exit_info.value.code == 0
    assert "--map MAP" in output.getvalue()


@pytest.fixture
def export(tmp_path: Path) -> Path:
    """A Manual export, hands and summaries, as the client names it."""
    folder = tmp_path / "in"
    folder.mkdir()
    for source, name in ((HANDS, "hands.txt"), (SUMMARIES, "summaries.txt")):
        text = source.read_text(encoding="utf-8").replace(FAKE_TOKEN, REAL_TOKEN)
        (folder / f"19247-{REAL_TOKEN}-20260717_095605-{name}").write_text(text, encoding="utf-8")
    return folder


def test_players_and_tokens_are_renamed_and_the_hands_still_parse(export: Path, tmp_path: Path) -> None:
    out = tmp_path / "out"
    mapping_file = tmp_path / "map.json"
    real_names = _seat_names((export / f"19247-{REAL_TOKEN}-20260717_095605-hands.txt").read_text(encoding="utf-8"))

    results = anonymize_hh.run("Unibet", [export], out, mapping_file)

    assert sorted((result.target.name, result.hands) for result in results) == [
        (f"19247-{FAKE_TOKEN}-20260717_095605-hands.txt", 2),
        (f"19247-{FAKE_TOKEN}-20260717_095605-summaries.txt", 0),
    ]
    mapping = json.loads(mapping_file.read_text(encoding="utf-8"))
    assert mapping["tokens"] == {REAL_TOKEN: FAKE_TOKEN}
    # The hero, named by the account token, stays Hero; everyone else is renamed.
    assert mapping["names"]["Hero"] == "Hero"
    assert real_names <= set(mapping["names"])
    hands = (out / f"19247-{FAKE_TOKEN}-20260717_095605-hands.txt").read_text(encoding="utf-8")
    assert _seat_names(hands) == {mapping["names"][name] for name in real_names}
    summaries = (out / f"19247-{FAKE_TOKEN}-20260717_095605-summaries.txt").read_text(encoding="utf-8")
    assert REAL_TOKEN not in hands + summaries
    # A summary names the same players as the hands, renamed alike.
    winner = next(line for line in summaries.splitlines() if line.startswith("1: ") and "Unibet_" not in line)
    assert winner.split()[1] in set(mapping["names"].values())


def test_a_second_run_reuses_the_mapping(export: Path, tmp_path: Path) -> None:
    mapping_file = tmp_path / "map.json"
    anonymize_hh.run("Unibet", [export], tmp_path / "first", mapping_file)
    first = mapping_file.read_text(encoding="utf-8")

    anonymize_hh.run("Unibet", [export], tmp_path / "second", mapping_file)

    assert mapping_file.read_text(encoding="utf-8") == first
    for path in (tmp_path / "first").iterdir():
        assert path.read_bytes() == (tmp_path / "second" / path.name).read_bytes()


def test_line_endings_and_byte_order_mark_are_kept(tmp_path: Path) -> None:
    folder = tmp_path / "in"
    folder.mkdir()
    text = CASH.read_text(encoding="utf-8").replace("\n", "\r\n")
    (folder / "cash.txt").write_bytes(b"\xef\xbb\xbf" + text.encode("utf-8"))

    anonymize_hh.run("Unibet", [folder], tmp_path / "out", tmp_path / "map.json")

    raw = (tmp_path / "out" / "cash.txt").read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    assert raw.count(b"\r\n") == text.count("\r\n")
    assert b"\n" not in raw.replace(b"\r\n", b"")


def test_a_player_who_sits_out_the_whole_hand_is_renamed_too(tmp_path: Path) -> None:
    # A cash player sitting out the whole hand is removed from ``hand.players``;
    # their name is in the file's seat lines all the same and must be renamed.
    folder = tmp_path / "in"
    folder.mkdir()
    (folder / "cash.txt").write_text(CASH.read_text(encoding="utf-8"), encoding="utf-8")
    sitting_out = _sitting_out_names(CASH.read_text(encoding="utf-8"))
    assert sitting_out

    anonymize_hh.run("Unibet", [folder], tmp_path / "out", tmp_path / "map.json")

    mapping = json.loads((tmp_path / "map.json").read_text(encoding="utf-8"))
    assert sitting_out <= set(mapping["names"])
    out = (tmp_path / "out" / "cash.txt").read_text(encoding="utf-8")
    assert all(name not in out for name in sitting_out)
    assert _sitting_out_names(out) == {mapping["names"][name] for name in sitting_out}


def test_an_unreadable_hand_refuses_the_whole_run(tmp_path: Path) -> None:
    # A hand the converter drops is a hand whose names it never reads: fail
    # closed instead of writing a file that still names them.
    folder = tmp_path / "in"
    folder.mkdir()
    lines = HANDS.read_text(encoding="utf-8").splitlines(keepends=True)
    (folder / "truncated.txt").write_text("".join(lines[: len(lines) // 2 + 5]), encoding="utf-8")

    with pytest.raises(ValueError, match="could not be read"):
        anonymize_hh.run("Unibet", [folder], tmp_path / "out", tmp_path / "map.json")

    assert not (tmp_path / "out").exists()
    assert not (tmp_path / "map.json").exists()


def test_a_file_with_neither_a_hand_nor_a_summary_is_refused(tmp_path: Path) -> None:
    folder = tmp_path / "in"
    folder.mkdir()
    (folder / "garbage.txt").write_text("hello world\nnot a hand history\n", encoding="utf-8")

    with pytest.raises(ValueError, match="neither a hand nor a tournament summary"):
        anonymize_hh.run("Unibet", [folder], tmp_path / "out", tmp_path / "map.json")

    assert not (tmp_path / "out").exists()


def test_a_summary_only_file_is_accepted(tmp_path: Path) -> None:
    folder = tmp_path / "in"
    folder.mkdir()
    (folder / "summaries.txt").write_text(SUMMARIES.read_text(encoding="utf-8"), encoding="utf-8")

    results = anonymize_hh.run("Unibet", [folder], tmp_path / "out", tmp_path / "map.json")

    assert [(result.target.name, result.hands) for result in results] == [("summaries.txt", 0)]


def test_a_pokerstars_summary_s_ranking_is_renamed(tmp_path: Path) -> None:
    # "  1: name (Country), $3.00 (100%)": the hand converter reads no one there (#854).
    folder = tmp_path / "in"
    folder.mkdir()
    shutil.copyfile(POKERSTARS_SUMMARY, folder / "sng.txt")

    anonymize_hh.run("PokerStars", [folder], tmp_path / "out", tmp_path / "map.json")

    ranking = [line for line in (tmp_path / "out" / "sng.txt").read_text(encoding="utf-8").splitlines() if ": " in line]
    assert ranking[-3:] == [
        "  1: alice (United Kingdom), $3.00 (100%)",
        "  2: bob (Belgium),",
        "  3: carol (Germany),",
    ]


def test_a_summary_the_converter_misclassifies_is_still_accepted(tmp_path: Path) -> None:
    # Winamax writes "Tournament summary" (lowercase s), which the converter's
    # isSummary() misses: the file counts as a failed hand, but its
    # "Player : name" lines say it is a supported summary.
    folder = tmp_path / "in"
    folder.mkdir()
    shutil.copyfile(WINAMAX_SUMMARY, folder / "expresso.txt")

    results = anonymize_hh.run("Winamax", [folder], tmp_path / "out", tmp_path / "map.json")

    assert [(result.target.name, result.hands) for result in results] == [("expresso.txt", 0)]


def test_a_player_name_in_the_file_name_is_renamed_too(tmp_path: Path) -> None:
    # In a file name "_" and "-" are separators, not name characters:
    # "hands_heidi.txt" must not publish "heidi".
    folder = tmp_path / "in"
    folder.mkdir()
    (folder / "19247-hands_heidi.txt").write_text(HANDS.read_text(encoding="utf-8"), encoding="utf-8")

    results = anonymize_hh.run("Unibet", [folder], tmp_path / "out", tmp_path / "map.json")

    assert len(results) == 1
    mapping = json.loads((tmp_path / "map.json").read_text(encoding="utf-8"))
    assert "heidi" not in results[0].target.name
    assert results[0].target.name == f"19247-hands_{mapping['names']['heidi']}.txt"


def test_names_are_replaced_in_one_pass() -> None:
    # Real "alice" becoming "bob" while real "bob" becomes "alice" must not
    # turn both into the same player.
    anonymizer = anonymize_hh.Anonymizer.__new__(anonymize_hh.Anonymizer)
    anonymizer.mapping = anonymize_hh.Mapping(names={"alice": "bob", "bob": "alice", "Jo": "carol"})

    assert anonymizer.rewrite("alice raises, bob calls, Jo128 folds, Jo checks") == (
        "bob raises, alice calls, Jo128 folds, carol checks"
    )


def test_nothing_is_written_when_a_name_would_survive(
    export: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(anonymize_hh.Anonymizer, "rewrite", lambda self, text, **kwargs: text)

    with pytest.raises(ValueError, match="would survive"):
        anonymize_hh.run("Unibet", [export], tmp_path / "out", tmp_path / "map.json")

    assert not (tmp_path / "out").exists()
    assert not (tmp_path / "map.json").exists()


def test_the_mapping_is_never_written_inside_the_repository(export: Path, tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="outside the repository"):
        anonymize_hh.run("Unibet", [export], tmp_path / "out", ROOT / "unibet-map.json")

    assert not (ROOT / "unibet-map.json").exists()


def test_the_cli_reports_each_file(export: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = anonymize_hh.main(
        ["--room", "Unibet", "--out", str(tmp_path / "out"), "--map", str(tmp_path / "map.json"), str(export)]
    )

    assert code == 0
    assert "2 hands" in capsys.readouterr().out
    shutil.rmtree(tmp_path / "out")


def test_a_batch_mapping_is_refused_and_left_as_it_was(tmp_path: Path) -> None:
    """Saving it back would drop the identifier tables and the date shift (#1626)."""
    mapping = tmp_path / "map.json"
    stored = '{"format": "fpdb-hh-batch-map/1", "names": {}, "hand": {"1": "2"}, "time_shift": {"s": "0"}}'
    mapping.write_text(stored, encoding="utf-8")

    with pytest.raises(ValueError, match="batch anonymizer"):
        anonymize_hh.Mapping.load(mapping)

    assert mapping.read_text(encoding="utf-8") == stored
