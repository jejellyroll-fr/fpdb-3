"""The corpus runner (#384): its report format, determinism, baseline comparison and replay."""

from __future__ import annotations

import functools
import io
import json
import shutil
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from fpdb_3_legacy import phh_export, phh_import, pokerkit_diff
from fpdb_3_legacy.parser_registry import get_parser_class
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from tools.corpus import fetch
from tools.corpus import run as runner

ROOT = Path(__file__).resolve().parents[1]
PHH_FIXTURES = ROOT / "tests" / "fixtures" / "phh"
WALK = "tests/fixtures/hands/pokerstars/holdem/walk.txt"
IPOKER = "tests/fixtures/hands/ipoker"
CANCELLED = "regression-test-files/cash/Stars/Flop/LO8-6max-USD-0.05-0.10-20090315.Hand-cancelled.txt"
GOOD_HAND = (PHH_FIXTURES / "nl_holdem_heads_up.phh").read_text(encoding="utf-8")
TOURNEY_HAND = GOOD_HAND + "level = 4\n"
TOURNEY_SIDECAR = '[tournament]\nnumber = "WSOP-2024-ME"\nname = "Main Event"\nbuyin = 100\nfee = 0\ncurrency = "USD"\n'


@pytest.fixture(scope="module")
def config():
    with runner.parser_config(ROOT) as parser_config:
        yield parser_config


@pytest.fixture(scope="module")
def registry():
    return fetch.load_registry()


def _local(registry, corpus_id: str, *sources: str) -> dict[str, fetch.Corpus]:
    """The registry with one checked-in entry pointed at other repository paths."""
    entries = dict(registry)
    entries[corpus_id] = replace(entries[corpus_id], source_urls=tuple(f"repository:{path}" for path in sources))
    return entries


def _case(report: dict, case_id: str) -> dict:
    (record,) = [record for record in report["cases"] if record["case"] == case_id]
    return record


def _phhs(*hands: str) -> str:
    return "".join(f"[{number}]\n{hand}\n" for number, hand in enumerate(hands, start=1))


# -- selections and report format -----------------------------------------------------


def test_selection_names_a_corpus_a_path_and_a_hand():
    selection = runner.Selection.parse("fpdb-native-fixtures:regression-test-files/cash/Stars/a b.txt#12")

    assert selection == runner.Selection("fpdb-native-fixtures", "regression-test-files/cash/Stars/a b.txt", 12)
    assert str(selection) == "fpdb-native-fixtures:regression-test-files/cash/Stars/a b.txt#12"
    assert str(runner.Selection.parse("fpdb-phh-fixtures")) == "fpdb-phh-fixtures"


def test_private_directory_plan_is_stable_anonymous_and_does_not_follow_links(tmp_path: Path) -> None:
    root = tmp_path / "private-player-folder"
    room = root / "PokerStars" / "nested"
    room.mkdir(parents=True)
    hand = room / "account-name.txt"
    hand.write_bytes((ROOT / WALK).read_bytes())
    (room / "notes.md").write_text("ignored", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_bytes(hand.read_bytes())
    try:
        (root / "PokerStars" / "linked.txt").symlink_to(outside)
    except OSError:
        pass

    first = runner.private_directory_plan(root)
    second = runner.private_directory_plan(root)

    assert first.files == second.files
    assert len(first.files) == 1
    visible_name, selected_path = first.files[0]
    assert visible_name.startswith("case-")
    assert "account-name" not in visible_name
    assert selected_path == hand
    assert first.rooms[visible_name] == "PokerStars"


def test_private_directory_root_supplies_the_room_for_direct_files(tmp_path: Path) -> None:
    root = tmp_path / "PokerStars"
    root.mkdir()
    hand = root / "account-name.txt"
    hand.write_bytes((ROOT / WALK).read_bytes())

    plan = runner.private_directory_plan(root)

    assert len(plan.files) == 1
    name, selected = plan.files[0]
    assert selected == hand
    assert plan.rooms[name] == "PokerStars"


def test_private_ipoker_name_preserves_only_the_skin_dispatch_marker(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    from tools.corpus import coverage  # noqa: PLC0415

    root = tmp_path / "private-player-folder"
    hand = root / "iPoker" / "winner" / "account-name.xml"
    hand.parent.mkdir(parents=True)
    hand.write_text("<private history />", encoding="utf-8")
    caplog.set_level("INFO", logger="fpdb_3_legacy.iPoker.dispatcher")

    plan = runner.private_directory_plan(root)

    name, selected = plan.files[0]
    assert selected == hand
    assert name.startswith("iPoker/winner/case-")
    assert "account-name" not in name
    assert coverage._parser_class_for(plan.rooms[name], name).__name__ == "WinnerIPoker"
    assert str(root) not in caplog.text
    assert "account-name.xml" not in caplog.text


def test_private_directory_sampling_applies_limit_and_seed(tmp_path: Path) -> None:
    root = tmp_path / "private-player-folder" / "PokerStars"
    root.mkdir(parents=True)
    for filename in ("one.txt", "two.txt", "three.txt"):
        (root / filename).write_bytes((ROOT / WALK).read_bytes())

    first = runner.private_directory_plan(root.parent, limit=1, seed=7)
    second = runner.private_directory_plan(root.parent, limit=1, seed=7)

    assert len(first.files) == 1
    assert first.files == second.files


def test_private_checkpoint_redacts_cases_before_flushing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "private-player-folder" / "PokerStars"
    root.mkdir(parents=True)
    (root / "account-name.txt").write_bytes((ROOT / WALK).read_bytes())
    checkpoint = tmp_path / "partial.jsonl"

    def interrupt_after_files(*_args, **_kwargs):
        raise RuntimeError("simulated interruption")

    monkeypatch.setattr(runner, "_finish_import_and_stats", interrupt_after_files)

    with pytest.raises(RuntimeError, match="simulated interruption"):
        runner.run(
            [],
            repository=ROOT,
            cache=tmp_path / "cache",
            directory=root.parent,
            checkpoint=checkpoint,
        )

    contents = checkpoint.read_text(encoding="utf-8")
    records = [json.loads(line) for line in contents.splitlines()[1:] if '"case"' in line]
    assert records
    assert "account-name" not in contents
    assert all(record["hand"] == "" for record in records)
    assert all(not record.get(field) for record in records for field in ("import_detail", "roundtrip_detail"))


def test_private_plan_includes_xml_and_paired_summary_files(tmp_path: Path) -> None:
    root = tmp_path / "private-player-folder" / "Winamax"
    root.mkdir(parents=True)
    cash = next((ROOT / "regression-test-files/cash/Winamax/Flop").glob("NLHE-*.txt"))
    summary = (
        ROOT
        / "regression-test-files/summaries/Winamax/20110305_Freeroll 150%80(5142226)_real_holdem_no-limit_summary.txt"
    )
    (root / "account-history.txt").write_bytes(cash.read_bytes())
    (root / "account-history.xml").write_text("<history />", encoding="utf-8")
    (root / summary.name).write_bytes(summary.read_bytes())
    (root / "notes.md").write_text("ignored", encoding="utf-8")

    plan = runner.private_directory_plan(root.parent)
    names = [name for name, _path in plan.files]

    assert len(names) == 3
    assert any(name.endswith(".xml") for name in names)
    assert any(name.endswith(summary.suffix) for name in names)
    assert all("notes" not in name for name in names)


def test_private_directory_cli_writes_anonymous_parse_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "private-player-folder"
    room = root / "PokerStars"
    room.mkdir(parents=True)
    hand = room / "account-name.txt"
    original = (ROOT / WALK).read_bytes()
    hand.write_bytes(original)
    (room / "second-account.txt").write_bytes(original)
    (room / "broken-account.txt").write_text("not a hand history", encoding="utf-8")
    output = tmp_path / "report.json"

    assert runner.main(["--directory", str(root), "--output", str(output)]) == 0
    serialized = output.read_text(encoding="utf-8") + capsys.readouterr().out

    assert "account-name" not in serialized
    assert str(root) not in serialized
    assert hand.read_bytes() == original
    assert '"local-private"' in serialized
    assert "case-" in serialized
    report = json.loads(output.read_text(encoding="utf-8"))
    assert all(not case["hand"] for case in report["cases"])
    case_ref = report["cases"][0]["case"]
    assert len(report["cases"]) >= 2
    replay_report = {
        "totals": {"files": 1, "cases": 1, runner.READ: 0, runner.SKIPPED: 0, runner.REJECTED: 1},
        "categories": {},
        "cases": [{"case": case_ref, "status": runner.REJECTED, "category": "parse-error", "reason": "redacted"}],
    }
    assert any("--case-ref " in line and case_ref in line for line in runner.summary_lines(replay_report))

    selected_output = tmp_path / "selected-report.json"
    assert runner.main(["--directory", str(root), "--case-ref", case_ref, "--output", str(selected_output)]) == 0
    selected = json.loads(selected_output.read_text(encoding="utf-8"))
    assert len(selected["cases"]) == 1
    assert selected["cases"][0]["case"] == case_ref


def test_a_file_and_one_of_its_hands_can_be_selected_together(tmp_path, registry):
    entries = _local(registry, "fpdb-phh-fixtures", "phh")
    (tmp_path / "phh").mkdir()
    (tmp_path / "phh" / "s.phhs").write_text(_phhs(GOOD_HAND, GOOD_HAND), encoding="utf-8")
    selections = [
        runner.Selection.parse("fpdb-phh-fixtures:phh/s.phhs#2"),
        runner.Selection.parse("fpdb-phh-fixtures:phh/s.phhs"),
    ]

    report = runner.run(selections, registry=entries, repository=tmp_path)

    assert report["selection"] == ["fpdb-phh-fixtures:phh/s.phhs", "fpdb-phh-fixtures:phh/s.phhs#2"]
    assert [record["case"] for record in report["cases"]] == [
        "fpdb-phh-fixtures:phh/s.phhs#1",
        "fpdb-phh-fixtures:phh/s.phhs#2",
    ]


@pytest.mark.parametrize("text", ["Upper", "corpus#3", "corpus:a/../b", "corpus:a//b", "corpus:x.txt#0", ""])
def test_selection_refuses_what_it_cannot_replay(text):
    with pytest.raises(fetch.CorpusError):
        runner.Selection.parse(text)


def test_report_sorts_cases_by_file_then_hand_number_and_reads_back(registry):
    cases = [
        runner.Case("fpdb-phh-fixtures", "b.phhs", 10, runner.READ, digest="d10"),
        runner.Case("fpdb-phh-fixtures", "b.phhs", 2, runner.REJECTED, "malformed", "not valid TOML"),
        runner.Case("fpdb-phh-fixtures", "a.phh", 1, runner.SKIPPED, "unsupported", "variant 'X'"),
    ]
    report = runner.build_report(
        [runner.Selection("fpdb-phh-fixtures")], None, {"fpdb-phh-fixtures": registry["fpdb-phh-fixtures"]}, cases
    )
    text = runner.dumps(report)

    assert [record["case"] for record in report["cases"]] == [
        "fpdb-phh-fixtures:a.phh#1",
        "fpdb-phh-fixtures:b.phhs#2",
        "fpdb-phh-fixtures:b.phhs#10",
    ]
    assert report["totals"] == {"files": 2, "cases": 3, "read": 1, "skipped": 1, "rejected": 1}
    assert report["categories"] == {"rejected/malformed": 1, "skipped/unsupported": 1}
    assert json.loads(text) == report
    assert runner.dumps(json.loads(text)) == text
    assert text.count("\n") == len(report) + 3 + len(cases)  # one line per header key and per case


# -- sampling ---------------------------------------------------------------------------


def _five_hand_corpus(tmp_path, registry):
    """A local PHH corpus of five one-hand files, a.phh through e.phh."""
    entries = _local(registry, "fpdb-phh-fixtures", "phh")
    (tmp_path / "phh").mkdir()
    for name in ("a.phh", "b.phh", "c.phh", "d.phh", "e.phh"):
        (tmp_path / "phh" / name).write_text(GOOD_HAND, encoding="utf-8")
    return entries, [runner.Selection.parse("fpdb-phh-fixtures:phh")]


def test_seeded_sampling_is_deterministic_and_recorded(tmp_path, registry):
    entries, selections = _five_hand_corpus(tmp_path, registry)

    first = runner.run(selections, registry=entries, repository=tmp_path, limit=3, seed=7)
    again = runner.run(selections, registry=entries, repository=tmp_path, limit=3, seed=7)
    other = runner.run(selections, registry=entries, repository=tmp_path, limit=3, seed=8)

    assert runner.dumps(first) == runner.dumps(again)
    assert first["sampling"] == {"method": "seeded", "seed": 7}
    ids = [record["case"] for record in first["cases"]]
    assert ids == ["fpdb-phh-fixtures:phh/b.phh#1", "fpdb-phh-fixtures:phh/c.phh#1", "fpdb-phh-fixtures:phh/d.phh#1"]
    assert ids != [record["case"] for record in other["cases"]]


def test_unseeded_sampling_keeps_the_first_n_and_records_the_method(tmp_path, registry):
    entries, selections = _five_hand_corpus(tmp_path, registry)

    limited = runner.run(selections, registry=entries, repository=tmp_path, limit=2)
    unlimited = runner.run(selections, registry=entries, repository=tmp_path)

    assert [record["case"] for record in limited["cases"]] == [
        "fpdb-phh-fixtures:phh/a.phh#1",
        "fpdb-phh-fixtures:phh/b.phh#1",
    ]
    assert limited["sampling"] == {"method": "first-n", "seed": None}
    assert unlimited["sampling"] == {"method": "all", "seed": None}
    assert len(unlimited["cases"]) == 5


def test_the_report_header_records_the_environment(tmp_path, registry):
    entries, selections = _five_hand_corpus(tmp_path, registry)

    report = runner.run(selections, registry=entries, repository=tmp_path)

    assert report["schema"] == runner.SCHEMA_VERSION
    environment = report["environment"]
    assert environment["fpdb_commit"] is None  # tmp_path is not a git checkout
    assert environment["python"]
    assert environment["platform"]


# -- resume ---------------------------------------------------------------------------------


def _crash_after(monkeypatch, count):
    """Patch the runner's _run_file to raise RuntimeError after `count` calls."""
    original = runner._run_file
    calls = {"n": 0}

    def crashing(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] > count:
            raise RuntimeError("simulated crash")
        return original(*args, **kwargs)

    monkeypatch.setattr(runner, "_run_file", crashing)


def test_case_from_record_round_trips():
    case = runner.Case(
        "fpdb-phh-fixtures",
        "tests/fixtures/phh/a.phh",
        3,
        runner.READ,
        hand="42",
        parser="PHH",
        digest="abc",
        import_outcome="ok",
        roundtrip_outcome="match",
        pokerkit_outcome="divergence",
        pokerkit_detail="{}",
        replay_outcome="ok",
        replay_detail='{"frames": 12}',
    )
    assert runner.Case.from_record(case.record()) == case
    case.phh_diagnostics = [("STUD_OPEN_PAIR_UNVERIFIABLE", "warning")]
    assert "_phh_diagnostics" not in case.record()
    line = io.StringIO()
    runner._write_records(line, [case])
    assert runner.Case.from_record(json.loads(line.getvalue())) == case

    minimal = runner.Case("c", "f.phh", None, runner.SKIPPED, "unsupported", "variant 'X'")
    assert runner.Case.from_record(minimal.record()).record() == minimal.record()


def test_phh_validation_summary_is_aggregated_and_redacted(tmp_path, monkeypatch):
    from fpdb_3_legacy import phh_import

    path = tmp_path / "warning.phh"
    path.write_text(GOOD_HAND, encoding="utf-8")
    real_build_hand = phh_import.build_hand

    def warning_hand(*args, **kwargs):
        hand = real_build_hand(*args, **kwargs)
        hand._phh_diagnostics = [
            {
                "code": "STUD_OPEN_PAIR_UNVERIFIABLE",
                "severity": "warning",
                "hand": "private-hand-id",
                "player": "private-player",
                "amount": "0.10",
            }
        ]
        return hand

    monkeypatch.setattr(phh_import, "build_hand", warning_hand)
    cases = runner._run_phh("local", "warning.phh", path, runner._Scrubber())
    report = runner.build_report([], None, {}, cases)

    assert report["phh_validation"] == {
        "accepted_with_warnings": 1,
        "diagnostics": {"STUD_OPEN_PAIR_UNVERIFIABLE": {"warning": 1}},
    }
    serialized = runner.dumps(report)
    assert "private-hand-id" not in serialized
    assert "private-player" not in serialized
    assert '"amount"' not in serialized


def test_checkpoint_survives_a_simulated_crash(tmp_path, registry, monkeypatch):
    entries, selections = _five_hand_corpus(tmp_path, registry)
    checkpoint = tmp_path / "partial.json"
    _crash_after(monkeypatch, 2)

    with pytest.raises(RuntimeError, match="simulated crash"):
        runner.run(selections, registry=entries, repository=tmp_path, checkpoint=checkpoint)

    resumed = runner.load_checkpoint(checkpoint)
    assert [record["case"] for record in resumed.records] == [
        "fpdb-phh-fixtures:phh/a.phh#1",
        "fpdb-phh-fixtures:phh/b.phh#1",
    ]
    assert resumed.markers == {
        ("fpdb-phh-fixtures:phh", "phh/a.phh"),
        ("fpdb-phh-fixtures:phh", "phh/b.phh"),
    }
    assert resumed.header["selection"] == ["fpdb-phh-fixtures:phh"]


def test_resume_completes_the_run_with_provenance(tmp_path, registry, monkeypatch):
    entries, selections = _five_hand_corpus(tmp_path, registry)
    whole = runner.run(selections, registry=entries, repository=tmp_path)

    checkpoint = tmp_path / "partial.json"
    _crash_after(monkeypatch, 2)
    with pytest.raises(RuntimeError, match="simulated crash"):
        runner.run(selections, registry=entries, repository=tmp_path, checkpoint=checkpoint)
    monkeypatch.undo()

    resumed = runner.load_checkpoint(checkpoint)
    final_checkpoint = tmp_path / "final.json"
    report = runner.run(selections, registry=entries, repository=tmp_path, checkpoint=final_checkpoint, resume=resumed)

    # Cases and every pre-existing header key are byte-identical to an
    # uninterrupted run; the "resumed" key is the only difference.
    assert report["cases"] == whole["cases"]
    assert report["resumed"] == {"from": str(checkpoint), "skipped_files": 2}
    assert {key: value for key, value in report.items() if key != "resumed"} == whole
    assert runner.dumps({key: value for key, value in report.items() if key != "resumed"}) == runner.dumps(whole)
    assert not runner.compare(report, whole).failed
    # The new checkpoint mirrors every case the run knows about.
    assert len(runner.load_checkpoint(final_checkpoint).records) == 5


def test_resume_refuses_import_db(tmp_path, capsys):
    partial = tmp_path / "partial.json"
    partial.write_text('{"format": "fpdb-corpus-checkpoint", "header": {}}\n', encoding="utf-8")

    assert runner.main(["--resume", str(partial), "--import-db"]) == 2
    assert "--resume cannot be combined with --import-db" in capsys.readouterr().err


def test_resume_keeps_sibling_hand_selections_of_one_file(tmp_path, registry, monkeypatch):
    """Two hand-specific selections of one file: an interrupt after the first
    must not let the second disappear from the completed report (#1313 review).

    Completion is tracked per (selection, file) by done markers, so the first
    selection's marker cannot mark its sibling complete.
    """
    entries = _local(registry, "fpdb-phh-fixtures", "phh")
    (tmp_path / "phh").mkdir()
    (tmp_path / "phh" / "s.phhs").write_text(_phhs(GOOD_HAND, GOOD_HAND), encoding="utf-8")
    selections = [
        runner.Selection.parse("fpdb-phh-fixtures:phh/s.phhs#1"),
        runner.Selection.parse("fpdb-phh-fixtures:phh/s.phhs#2"),
    ]
    whole = runner.run(selections, registry=entries, repository=tmp_path)
    assert [record["case"] for record in whole["cases"]] == [
        "fpdb-phh-fixtures:phh/s.phhs#1",
        "fpdb-phh-fixtures:phh/s.phhs#2",
    ]

    checkpoint = tmp_path / "partial.json"
    _crash_after(monkeypatch, 1)
    with pytest.raises(RuntimeError, match="simulated crash"):
        runner.run(selections, registry=entries, repository=tmp_path, checkpoint=checkpoint)
    monkeypatch.undo()

    resumed = runner.load_checkpoint(checkpoint)
    assert [record["case"] for record in resumed.records] == ["fpdb-phh-fixtures:phh/s.phhs#1"]
    report = runner.run(selections, registry=entries, repository=tmp_path, resume=resumed)

    assert report["cases"] == whole["cases"]
    assert report["resumed"]["skipped_files"] == 1


def test_resume_rereads_a_file_interrupted_mid_write(tmp_path, registry, monkeypatch):
    """A crash during a file's record writes leaves a prefix on disk; the prefix
    must not mark the file complete — the resume re-reads it whole (#1313 review).
    """
    entries = _local(registry, "fpdb-phh-fixtures", "phh")
    (tmp_path / "phh").mkdir()
    (tmp_path / "phh" / "s.phhs").write_text(_phhs(GOOD_HAND, GOOD_HAND, GOOD_HAND), encoding="utf-8")
    selections = [runner.Selection.parse("fpdb-phh-fixtures:phh")]
    whole = runner.run(selections, registry=entries, repository=tmp_path)
    assert len(whole["cases"]) == 3

    checkpoint = tmp_path / "partial.json"
    original = runner._write_records
    written = []

    def crashing(handle, cases):
        if written:
            raise RuntimeError("simulated crash")
        written.extend(cases)
        original(handle, cases)

    monkeypatch.setattr(runner, "CASE_BATCH", 1)
    monkeypatch.setattr(runner, "_write_records", crashing)
    with pytest.raises(RuntimeError, match="simulated crash"):
        runner.run(selections, registry=entries, repository=tmp_path, checkpoint=checkpoint)
    monkeypatch.undo()

    resumed = runner.load_checkpoint(checkpoint)
    assert len(resumed.records) == 1
    assert not resumed.markers  # the file never completed: no done marker was written
    report = runner.run(selections, registry=entries, repository=tmp_path, resume=resumed)

    assert report["cases"] == whole["cases"]
    assert report["resumed"]["skipped_files"] == 0


def test_load_checkpoint_tolerates_a_torn_final_line(tmp_path, registry, monkeypatch):
    """A crash can tear only the line being written; a partial final line must
    not reject the whole checkpoint (#1313 review)."""
    entries, selections = _five_hand_corpus(tmp_path, registry)
    checkpoint = tmp_path / "partial.json"
    _crash_after(monkeypatch, 2)
    with pytest.raises(RuntimeError, match="simulated crash"):
        runner.run(selections, registry=entries, repository=tmp_path, checkpoint=checkpoint)
    monkeypatch.undo()
    with checkpoint.open("a", encoding="utf-8") as handle:
        handle.write('{"case": "fpdb-phh-fixtures:phh/c.phh#1", "status": "RE')

    resumed = runner.load_checkpoint(checkpoint)
    assert [record["case"] for record in resumed.records] == [
        "fpdb-phh-fixtures:phh/a.phh#1",
        "fpdb-phh-fixtures:phh/b.phh#1",
    ]
    report = runner.run(selections, registry=entries, repository=tmp_path, resume=resumed)
    assert len(report["cases"]) == 5


def test_load_checkpoint_refuses_a_torn_middle_line(tmp_path):
    """Only the final line can be a crash tear; a torn line before others is
    corruption and is refused."""
    path = tmp_path / "partial.json"
    path.write_text(
        '{"format": "fpdb-corpus-checkpoint", "header": {}}\n'
        '{"case": "c:a.phh#1"}\n'
        '{"case": "c:b.phh#1", "status": "RE\n'
        '{"case": "c:c.phh#1"}\n',
        encoding="utf-8",
    )
    with pytest.raises(fetch.CorpusError):
        runner.load_checkpoint(path)


def test_load_checkpoint_accepts_a_completed_report(tmp_path, registry):
    entries, selections = _five_hand_corpus(tmp_path, registry)
    report = runner.run(selections, registry=entries, repository=tmp_path)
    path = tmp_path / "report.json"
    path.write_text(runner.dumps(report), encoding="utf-8")

    resumed = runner.load_checkpoint(path)
    assert len(resumed.records) == 5
    assert resumed.header["selection"] == ["fpdb-phh-fixtures:phh"]

    again = runner.run(selections, registry=entries, repository=tmp_path, resume=resumed)
    assert again["cases"] == report["cases"]
    assert again["resumed"]["skipped_files"] == 5


def test_load_report_points_at_resume_for_a_checkpoint(tmp_path):
    path = tmp_path / "partial.json"
    path.write_text('{"format": "fpdb-corpus-checkpoint", "header": {}}\n{"case": "c:f.phh#1"}\n', encoding="utf-8")
    with pytest.raises(fetch.CorpusError, match="--resume"):
        runner.load_report(path)


def test_main_resumes_in_place_from_the_checkpoint_header(tmp_path, capsys, monkeypatch):
    output = tmp_path / "report.json"
    assert runner.main(["--corpus", "fpdb-phh-fixtures", "--limit", "5", "--output", str(output)]) == 0
    whole = json.loads(output.read_text(encoding="utf-8"))
    capsys.readouterr()

    _crash_after(monkeypatch, 2)
    with pytest.raises(RuntimeError, match="simulated crash"):
        runner.main(["--corpus", "fpdb-phh-fixtures", "--limit", "5", "--output", str(output)])
    monkeypatch.undo()
    capsys.readouterr()

    # No --corpus: the selection and limit come back from the checkpoint header.
    assert runner.main(["--resume", str(output), "--output", str(output)]) == 0
    out = capsys.readouterr().out
    assert "resumed from" in out
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["cases"] == whole["cases"]
    assert report["resumed"]["skipped_files"] == 2
    assert report["limit"] == 5


@pytest.mark.parametrize("step", ["build", "hand_digest"])
def test_a_crash_on_one_phh_hand_is_that_hand_s_and_the_next_ones_are_read(tmp_path, registry, monkeypatch, step):
    """A failure of fpdb is not a malformed hand (#1536)."""
    entries = _local(registry, "fpdb-phh-fixtures", "phh")
    (tmp_path / "phh").mkdir()
    (tmp_path / "phh" / "s.phhs").write_text(_phhs(GOOD_HAND, GOOD_HAND, GOOD_HAND), encoding="utf-8")
    owner = phh_import._Builder if step == "build" else runner
    original, calls = getattr(owner, step), []

    def failing(*args, **kwargs):
        calls.append(args)
        if len(calls) == 2:
            raise RuntimeError("injected")
        return original(*args, **kwargs)

    monkeypatch.setattr(owner, step, failing)

    report = runner.run([runner.Selection.parse("fpdb-phh-fixtures")], registry=entries, repository=tmp_path)

    assert [(case["case"].rpartition("#")[2], case["status"], case["category"]) for case in report["cases"]] == [
        ("1", runner.READ, ""),
        ("2", runner.REJECTED, "crash"),
        ("3", runner.READ, ""),
    ]
    assert report["cases"][1]["reason"] == "injected"


def test_a_crash_while_reimporting_an_export_is_an_error_not_a_refusal(tmp_path, registry, monkeypatch):
    entries, _selections = _five_hand_corpus(tmp_path, registry)
    build = phh_import._Builder.build

    def failing(self):
        if self.document.source.endswith("hand.phh"):  # the exported copy
            raise RuntimeError("injected")
        return build(self)

    monkeypatch.setattr(phh_import._Builder, "build", failing)
    selection = [runner.Selection.parse("fpdb-phh-fixtures:phh/a.phh")]
    report = runner.run(selection, registry=entries, repository=tmp_path, round_trip=True)

    (case,) = report["cases"]
    assert (case["status"], case["roundtrip"], case["roundtrip_detail"]) == (runner.READ, runner.RT_ERROR, "injected")


def test_an_export_crash_is_an_fpdb_error_of_the_pokerkit_stage(monkeypatch):
    def failing(_hand):
        raise RuntimeError("injected")

    monkeypatch.setattr(phh_export, "export_hand_to_phh", failing)
    assert runner._pokerkit_native(None, runner._Scrubber()) == ("fpdb-error", "injected")


@pytest.mark.parametrize(
    ("error", "outcome"),
    [
        (RuntimeError("injected"), "fpdb-error"),
        (phh_import.PHHImportError(phh_import.MALFORMED, "injected"), "fpdb-refused"),
    ],
)
def test_the_pokerkit_stage_tells_a_crash_of_fpdb_from_a_refusal(monkeypatch, error, outcome):
    """PokerKit itself is stubbed: it is not a dependency, and its own tests skip without it."""

    def failing(_self):
        raise error

    monkeypatch.setattr(pokerkit_diff, "available", lambda: True)
    monkeypatch.setattr(pokerkit_diff, "pokerkit_snapshot", lambda _text: {})
    monkeypatch.setattr(phh_import._Builder, "build", failing)

    found, detail = runner._pokerkit(GOOD_HAND, runner._Scrubber())

    assert found == outcome
    assert "injected" in detail


def _interrupted(tmp_path, monkeypatch, selections, entries, **options) -> Path:
    """The checkpoint of a run stopped after its second file."""
    checkpoint = tmp_path / "partial.json"
    with monkeypatch.context() as patch:
        _crash_after(patch, 2)
        with pytest.raises(RuntimeError, match="simulated crash"):
            runner.run(selections, registry=entries, repository=tmp_path, checkpoint=checkpoint, **options)
    return checkpoint


@pytest.mark.parametrize(
    ("changed", "difference"),
    [
        ({"seed": 8}, "sampling.seed: 7 -> 8"),
        ({"seed": None}, "sampling.method: seeded -> first-n"),
        ({"limit": 4}, "limit: 3 -> 4"),
        ({"stratified": True}, "sampling.method: seeded -> stratified"),
        ({"replay": True}, "stages: ['round-trip'] -> ['replay', 'round-trip']"),
        ({"round_trip": False}, "stages: ['round-trip'] -> []"),
    ],
)
def test_resume_refuses_other_options(tmp_path, registry, monkeypatch, changed, difference):
    """Cases of two different runs never share one report (#1535)."""
    entries, selections = _five_hand_corpus(tmp_path, registry)
    options = {"limit": 3, "seed": 7, "round_trip": True}
    checkpoint = _interrupted(tmp_path, monkeypatch, selections, entries, **options)
    before = checkpoint.read_bytes()
    planned = []
    monkeypatch.setattr(runner, "_plan", lambda *args, **kwargs: planned.append(args))

    with pytest.raises(fetch.CorpusError) as refused:
        runner.run(
            selections,
            registry=entries,
            repository=tmp_path,
            checkpoint=checkpoint,
            resume=runner.load_checkpoint(checkpoint),
            **{**options, **changed},
        )

    assert difference in str(refused.value)
    assert not planned  # refused before the corpus files are even listed
    assert checkpoint.read_bytes() == before  # an in-place resume loses nothing


@pytest.mark.parametrize("stratified", [False, True])
def test_a_refused_resume_does_not_read_a_downloaded_corpus(tmp_path, registry, monkeypatch, stratified):
    """Verifying the cached archive reads all of it: only a compatible resume pays for that."""
    folder = tmp_path / "dataset"
    for name in ("x/a.phh", "x/b.phh", "y/c.phh", "y/d.phh"):
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(GOOD_HAND, encoding="utf-8")
    verified = []
    monkeypatch.setattr(fetch, "verify", lambda corpus, _cache: verified.append(corpus.id) or folder)
    selections = [runner.Selection.parse("phh-dataset-v4")]
    options = {"limit": 4, "seed": 7, "stratified": stratified}
    checkpoint = _interrupted(tmp_path, monkeypatch, selections, registry, **options)
    assert verified == ["phh-dataset-v4"]

    def resumed(**changed):
        source = runner.load_checkpoint(checkpoint)
        return runner.run(selections, registry=registry, repository=tmp_path, resume=source, **{**options, **changed})

    with pytest.raises(fetch.CorpusError, match="sampling.seed: 7 -> 8"):
        resumed(seed=8)
    assert verified == ["phh-dataset-v4"]
    assert resumed()["totals"]["cases"] == 4
    assert verified == ["phh-dataset-v4"] * 2


def test_resume_refuses_another_selection(tmp_path, registry, monkeypatch):
    entries, selections = _five_hand_corpus(tmp_path, registry)
    checkpoint = _interrupted(tmp_path, monkeypatch, selections, entries)
    other = [runner.Selection.parse("fpdb-phh-fixtures:phh/e.phh")]

    with pytest.raises(fetch.CorpusError, match="selection: "):
        runner.run(other, registry=entries, repository=tmp_path, resume=runner.load_checkpoint(checkpoint))


def test_resume_refuses_another_revision_or_corpus_and_names_each(tmp_path, registry, monkeypatch):
    entries, selections = _five_hand_corpus(tmp_path, registry)
    monkeypatch.setattr(runner, "_git_commit", lambda _repository: "old-commit")
    checkpoint = _interrupted(tmp_path, monkeypatch, selections, entries)
    monkeypatch.setattr(runner, "_git_commit", lambda _repository: "new-commit")
    corpus = entries["fpdb-phh-fixtures"]
    entries["fpdb-phh-fixtures"] = replace(corpus, version="v-next", sha256="f" * 64)

    with pytest.raises(fetch.CorpusError) as refused:
        runner.run(selections, registry=entries, repository=tmp_path, resume=runner.load_checkpoint(checkpoint))

    message = str(refused.value)
    assert "environment.fpdb_commit: old-commit -> new-commit" in message
    assert f"corpora.fpdb-phh-fixtures.version: {corpus.version} -> v-next" in message
    assert "corpora.fpdb-phh-fixtures.sha256: " in message
    assert "sampling" not in message


@pytest.mark.parametrize("whole", [False, True])
def test_resume_refuses_a_file_that_records_no_stages(tmp_path, registry, monkeypatch, whole):
    """Nothing tells which stages an older runner's cases went through."""
    entries, selections = _five_hand_corpus(tmp_path, registry)
    if whole:
        path = tmp_path / "report.json"
        report = runner.run(selections, registry=entries, repository=tmp_path)
        path.write_text(
            runner.dumps({**{k: v for k, v in report.items() if k != "stages"}, "schema": 6}), encoding="utf-8"
        )
    else:
        path = _interrupted(tmp_path, monkeypatch, selections, entries)
        first, *rest = path.read_text(encoding="utf-8").splitlines()
        header = json.loads(first)
        del header["header"]["stages"]
        path.write_text("\n".join([json.dumps(header), *rest]) + "\n", encoding="utf-8")

    with pytest.raises(fetch.CorpusError, match="stages: not recorded -> "):
        runner.run(selections, registry=entries, repository=tmp_path, resume=runner.load_checkpoint(path))


def test_resume_refuses_a_completed_report_of_another_run(tmp_path, registry):
    entries, selections = _five_hand_corpus(tmp_path, registry)
    path = tmp_path / "report.json"
    report = runner.run(selections, registry=entries, repository=tmp_path, limit=3, seed=7)
    path.write_text(runner.dumps(report), encoding="utf-8")

    with pytest.raises(fetch.CorpusError, match="sampling.seed: 7 -> 8"):
        runner.run(
            selections,
            registry=entries,
            repository=tmp_path,
            limit=3,
            seed=8,
            resume=runner.load_checkpoint(path),
        )


def _commit_all(repository: Path, *paths: str) -> None:
    git = shutil.which("git")
    assert git is not None
    identity = ("-c", "user.name=alice", "-c", "user.email=alice@example.com", "-c", "commit.gpgsign=false")
    for arguments in (("init", "-q"), ("add", *paths), (*identity, "commit", "-q", "-m", "corpus")):
        # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit
        subprocess.run(  # nosec B603 - fixed argv, no shell
            [git, "-C", str(repository), *arguments], check=True, capture_output=True
        )


def test_resume_refuses_a_changed_working_copy(tmp_path, registry, monkeypatch):
    """A checked-in corpus has no checksum: its local edits must count (#1535)."""
    entries, selections = _five_hand_corpus(tmp_path, registry)
    (tmp_path / "tools/corpus/baselines").mkdir(parents=True)
    baseline = tmp_path / "tools/corpus/baselines/tiny.json"
    baseline.write_text("{}", encoding="utf-8")
    _commit_all(tmp_path, "phh", "tools")
    checkpoint = _interrupted(tmp_path, monkeypatch, selections, entries)
    assert runner.load_checkpoint(checkpoint).header["environment"]["worktree"] is None

    # A baseline can be the --output itself, so writing one changes nothing.
    baseline.write_text("[]", encoding="utf-8")
    resumed = runner.run(selections, registry=entries, repository=tmp_path, resume=runner.load_checkpoint(checkpoint))
    assert resumed["totals"]["cases"] == 5

    (tmp_path / "phh" / "a.phh").write_text(GOOD_HAND + "# edited\n", encoding="utf-8")
    with pytest.raises(fetch.CorpusError, match="environment.worktree: None -> [0-9a-f]{16}"):
        runner.run(selections, registry=entries, repository=tmp_path, resume=runner.load_checkpoint(checkpoint))


def test_a_tracked_output_does_not_block_its_own_resume(tmp_path, registry, monkeypatch):
    """Writing the checkpoint changes a tracked file; the run's inputs are the same."""
    entries, selections = _five_hand_corpus(tmp_path, registry)
    for name in ("partial.json", "other.json"):
        (tmp_path / name).write_text("{}", encoding="utf-8")
    _commit_all(tmp_path, "phh", "partial.json", "other.json")
    checkpoint = _interrupted(tmp_path, monkeypatch, selections, entries)
    assert runner.load_checkpoint(checkpoint).header["environment"]["worktree"] is None

    def resumed(output):
        source = runner.load_checkpoint(checkpoint)
        return runner.run(selections, registry=entries, repository=tmp_path, checkpoint=output, resume=source)

    assert resumed(tmp_path / "other.json")["totals"]["cases"] == 5
    (tmp_path / "other.json").write_text("{}", encoding="utf-8")
    assert resumed(checkpoint)["totals"]["cases"] == 5

    (tmp_path / "other.json").write_text("[]", encoding="utf-8")  # not a file of this run any more
    with pytest.raises(fetch.CorpusError, match="environment.worktree: "):
        resumed(checkpoint)


def test_a_failed_git_diff_is_not_a_clean_working_copy(tmp_path):
    assert runner._git_worktree(tmp_path) == "unknown"  # not a git checkout


def test_main_resumes_with_the_recorded_stages(tmp_path, capsys, monkeypatch):
    output = tmp_path / "report.json"
    command = ["--corpus", "fpdb-phh-fixtures", "--limit", "5", "--output", str(output)]
    with monkeypatch.context() as patch:
        _crash_after(patch, 2)
        with pytest.raises(RuntimeError, match="simulated crash"):
            runner.main([*command, "--round-trip"])
    before = output.read_bytes()

    # Spelled out, the command line must repeat the stage; the refusal is a usage error.
    assert runner.main([*command, "--resume", str(output)]) == 2
    assert "stages: ['round-trip'] -> []" in capsys.readouterr().err
    assert output.read_bytes() == before

    assert runner.main(["--resume", str(output), "--output", str(output)]) == 0
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["stages"] == ["round-trip"]
    assert all("roundtrip" in record for record in report["cases"] if record["status"] == runner.READ)


def test_main_resumes_a_filtered_run_from_its_recorded_files(tmp_path, capsys, monkeypatch):
    """--site and --parser are recorded as the files they selected, so a resume keeps to them."""
    output = tmp_path / "report.json"
    filters = ["--site", "Betclic", "--parser", "Betclic"]
    assert runner.main([*filters, "--output", str(output)]) == 0
    whole = json.loads(output.read_text(encoding="utf-8"))
    assert whole["totals"]["files"] > 2
    with monkeypatch.context() as patch:
        _crash_after(patch, 2)
        with pytest.raises(RuntimeError, match="simulated crash"):
            runner.main([*filters, "--output", str(output)])
    before = output.read_bytes()
    capsys.readouterr()

    assert runner.main([*filters, "--resume", str(output), "--output", str(output)]) == 2
    assert "--site/--parser cannot be combined with --resume" in capsys.readouterr().err
    assert output.read_bytes() == before

    assert runner.main(["--resume", str(output), "--output", str(output)]) == 0
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["resumed"]["skipped_files"] == 2
    assert report["selection"] == whole["selection"]
    assert report["cases"] == whole["cases"]


def test_main_refuses_to_resume_an_import_run(tmp_path, capsys):
    partial = tmp_path / "partial.json"
    header = {"selection": ["fpdb-phh-fixtures"], "stages": ["import-db"]}
    partial.write_text(json.dumps({"format": runner.CHECKPOINT_FORMAT, "header": header}) + "\n", encoding="utf-8")

    assert runner.main(["--resume", str(partial)]) == 2
    assert "was written with --import-db or --stats" in capsys.readouterr().err


def test_reasons_lose_machine_specific_text(tmp_path):
    scrub = runner._Scrubber()
    scrub.add(tmp_path)

    reason = scrub(f"cannot read {tmp_path}/hands/a.txt:\n  <Hand object at 0x10ef3a2b0>")

    assert reason == "cannot read hands/a.txt: <Hand object at 0x?>"
    assert len(scrub("x" * 1000)) == runner.MAX_REASON


def test_every_room_directory_names_a_converter():
    for room in set(runner.ROOM_DIRECTORIES.values()):
        assert get_parser_class(room)


def test_room_comes_from_the_corpus_site_or_the_first_room_directory(registry):
    native = registry["fpdb-native-fixtures"]

    assert runner.room_for("regression-test-files/cash/Stars/Flop/a.txt", native) == "PokerStars"
    assert runner.room_for("tests/fixtures/hands/kingclub/a.txt", native) == "KingsClub"
    assert runner.room_for("regression-test-files/cash/TheBigGame/a.txt", native) is None
    assert runner.room_for("anything/a.txt", replace(native, site="PokerStars")) == "PokerStars"


# -- baseline comparison --------------------------------------------------------------


def _record(case: str, status: str = runner.READ, **fields) -> dict:
    return {
        "case": case,
        "status": status,
        "category": "",
        "reason": "",
        "hand": "1",
        "parser": "P",
        "digest": "d",
    } | fields


def test_comparison_tells_regressions_from_changes_and_improvements():
    baseline = {
        "cases": [
            _record("c:f#1"),
            _record("c:f#2"),
            _record("c:f#3", runner.REJECTED, category="partial"),
            _record("c:f#4"),
            _record("c:f#5"),
            _record("c:f#6", reason="old wording"),
        ]
    }
    current = {
        "cases": [
            _record("c:f#1"),
            _record("c:f#2", runner.REJECTED, category="crash", reason="KeyError: 'x'"),
            _record("c:f#3"),
            _record("c:f#4", digest="other"),
            _record("c:f#6", reason="new wording"),
            _record("c:f#7"),
        ]
    }

    comparison = runner.compare(baseline, current)

    assert comparison.regressions == ["c:f#2: read -> rejected/crash (KeyError: 'x')", "c:f#5: read -> absent"]
    assert comparison.changes == ["c:f#4: read -> read: digest differ"]
    assert comparison.improvements == ["c:f#3: rejected/partial -> read"]
    assert comparison.new == ["c:f#7: absent -> read"]
    assert comparison.failed
    assert not runner.compare(baseline, baseline).failed


# -- without a baseline ---------------------------------------------------------------


@pytest.fixture
def two_corpora(tmp_path, registry, monkeypatch):
    """main() on a PHH file and a native one of the test's own; the PHH one holds refused hands too."""
    entries = _local(_local(registry, "fpdb-phh-fixtures", "phh"), "fpdb-native-fixtures", "native")
    monkeypatch.setattr(fetch, "load_registry", lambda: entries)
    monkeypatch.setattr(runner, "run", functools.partial(runner.run, repository=tmp_path))
    unsupported = GOOD_HAND.replace('variant = "NT"', 'variant = "XX"')
    partial = GOOD_HAND.replace('"p2 f",', "")
    shutil.copy(ROOT / "HUD_config.xml", tmp_path)
    (tmp_path / "phh").mkdir()
    (tmp_path / "phh" / "a.phhs").write_text(_phhs(GOOD_HAND, "variant = ", unsupported, partial), encoding="utf-8")
    (tmp_path / "native" / "pokerstars").mkdir(parents=True)
    shutil.copy(ROOT / WALK, tmp_path / "native" / "pokerstars" / "walk.txt")
    output = tmp_path / "report.json"
    return ["--corpus", "fpdb-phh-fixtures", "--corpus", "fpdb-native-fixtures", "--output", str(output)], output


def test_refused_hands_do_not_fail_a_run_without_a_baseline(two_corpora, capsys):
    arguments, output = two_corpora

    assert runner.main(arguments) == 0

    categories = runner.load_report(output)["categories"]
    assert {"rejected/malformed", "rejected/partial", "skipped/unsupported"} <= set(categories)
    assert "rejected/crash" not in categories
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("where", ["phh", "phh-build", "native"])
def test_a_parser_crash_fails_a_run_without_a_baseline(two_corpora, monkeypatch, capsys, where):
    """The weekly run has no baseline and stayed green (#1537)."""
    arguments, output = two_corpora

    def crashing(*_args, **_kwargs):
        raise RuntimeError("injected")

    if where == "phh":
        monkeypatch.setattr("fpdb_3_legacy.phh_import.iter_documents", crashing)
    elif where == "phh-build":  # every hand that reaches the builder crashes on its own
        monkeypatch.setattr("fpdb_3_legacy.phh_import._Builder.build", crashing)
    else:
        monkeypatch.setattr(PokerStars, "readHandInfo", crashing)

    assert runner.main(arguments) == 1

    report = runner.load_report(output)  # written before the run fails
    crashes = [case for case in report["cases"] if case["category"] == "crash"]
    assert len(crashes) > 1 if where == "phh-build" else len(crashes) == 1
    assert capsys.readouterr().err == f"parsers: {len(crashes)} crashes\n"
    for crash in crashes:
        assert (crash["status"], crash["reason"]) == (runner.REJECTED, "injected")
        assert crash["case"].startswith(f"fpdb-{where.partition('-')[0]}-fixtures:")


def test_a_crash_the_baseline_already_has_does_not_fail_the_comparison(two_corpora, monkeypatch, capsys):
    arguments, output = two_corpora

    def crashing(*_args, **_kwargs):
        raise RuntimeError("injected")

    monkeypatch.setattr(PokerStars, "readHandInfo", crashing)
    assert runner.main(arguments) == 1
    assert runner.main(["--baseline", str(output)]) == 0
    capsys.readouterr()


def test_the_summary_lists_the_crashes_before_the_refused_hands():
    refused = [
        runner.Case("fpdb-phh-fixtures", "a.phhs", index, runner.REJECTED, "malformed", "bad") for index in range(1, 30)
    ]
    crash = runner.Case("fpdb-phh-fixtures", "z.phhs", 1, runner.REJECTED, "crash", "injected")
    report = runner.build_report([], None, fetch.load_registry(), [*refused, crash])

    listed = [line for line in runner.summary_lines(report) if line.startswith("REJECTED ")]

    assert len(listed) == 20
    assert listed[0] == "REJECTED fpdb-phh-fixtures:z.phhs#1 [crash] injected"


# -- end to end, on fixtures the repository already has --------------------------------


def test_native_and_phh_fixtures_run_to_the_same_bytes_twice(config):
    selections = [
        runner.Selection("fpdb-native-fixtures", WALK),
        runner.Selection("fpdb-native-fixtures", CANCELLED),
        runner.Selection("fpdb-phh-fixtures"),
    ]

    first = runner.run(selections, config=config)
    second = runner.run(list(reversed(selections)), config=config)

    assert runner.dumps(first) == runner.dumps(second)
    walk = _case(first, f"fpdb-native-fixtures:{WALK}#1")
    assert walk["status"] == runner.READ
    assert walk["parser"] == "PokerStars"
    assert walk["hand"].isdigit()
    assert len(walk["digest"]) == 16
    cancelled = [record for record in first["cases"] if CANCELLED in record["case"]]
    assert [(record["status"], record["category"]) for record in cancelled] == [(runner.REJECTED, "partial")]
    phh = [record for record in first["cases"] if record["case"].startswith("fpdb-phh-fixtures:")]
    assert len(phh) == len(list(PHH_FIXTURES.glob("*.phh")))
    assert {record["status"] for record in phh} == {runner.READ}
    assert all(record["case"].startswith("fpdb-phh-fixtures:tests/fixtures/phh/") for record in phh)
    assert str(ROOT) not in runner.dumps(first)


def test_the_ipoker_cash_fixtures_keep_their_authentic_euro_byte(config):
    """Every hand of the iPoker corpus fixtures parses (#384).

    Both cash files are byte-identical copies of the authentic samples in
    regression-test-files/cash/iPoker/Flop, with the euro sign as its cp1252
    byte 0x80. A scrubbing pass once re-encoded that byte as the four literal
    characters ``\\x80``, which no currency pattern of the parser matches:
    every hand of both files was rejected as a partial history with 0 players
    found, and the tiny baseline recorded those rejections as if expected.
    """
    report = runner.run([runner.Selection("fpdb-native-fixtures", IPOKER)], config=config)

    cases = {record["hand"]: record for record in report["cases"]}
    for hand_id in ("3422554295", "3422554305", "3858162574", "3858162748", "3858162919"):
        assert cases[hand_id]["status"] == runner.READ, hand_id
        assert cases[hand_id]["parser"] == "iPoker"
    assert all(record["status"] == runner.READ for record in report["cases"])


def test_report_does_not_depend_on_where_the_corpus_lies(tmp_path, registry, config):
    reports = []
    for checkout in ("one", "elsewhere/two"):
        repository = tmp_path / checkout
        shutil.copytree(PHH_FIXTURES, repository / "phh")
        (repository / "phh" / "broken.phhs").write_text(
            _phhs(GOOD_HAND, "variant = [", 'variant = "OFC"'), encoding="utf-8"
        )
        (repository / "hands" / "pokerstars").mkdir(parents=True)
        shutil.copy(ROOT / WALK, repository / "hands" / "pokerstars" / "walk.txt")
        entries = _local(_local(registry, "fpdb-phh-fixtures", "phh"), "fpdb-native-fixtures", "hands")
        selections = [runner.Selection("fpdb-phh-fixtures"), runner.Selection("fpdb-native-fixtures")]
        reports.append(runner.dumps(runner.run(selections, registry=entries, repository=repository, config=config)))

    assert reports[0] == reports[1]
    assert str(tmp_path) not in reports[0]


def test_bad_hands_are_classified_and_a_baseline_catches_the_regression(tmp_path, registry):
    entries = _local(registry, "fpdb-phh-fixtures", "phh")
    hands = tmp_path / "phh" / "session.phhs"
    hands.parent.mkdir()
    hands.write_text(_phhs(GOOD_HAND, GOOD_HAND.replace("Bob", "Carl"), 'variant = "OFC"'), encoding="utf-8")
    selection = [runner.Selection("fpdb-phh-fixtures")]
    baseline = runner.run(selection, registry=entries, repository=tmp_path)

    hands.write_text(_phhs(GOOD_HAND, "variant = [", 'variant = "OFC"'), encoding="utf-8")
    current = runner.run(selection, registry=entries, repository=tmp_path)

    statuses = [(record["case"], record["status"], record["category"]) for record in current["cases"]]
    assert statuses == [
        ("fpdb-phh-fixtures:phh/session.phhs#1", runner.READ, ""),
        ("fpdb-phh-fixtures:phh/session.phhs#2", runner.REJECTED, "malformed"),
        ("fpdb-phh-fixtures:phh/session.phhs#3", runner.SKIPPED, "unsupported"),
    ]
    comparison = runner.compare(baseline, current)
    assert [line.split(":")[1] for line in comparison.regressions] == ["phh/session.phhs#2"]
    assert comparison.failed


def test_a_case_id_replays_exactly_that_case(tmp_path, registry):
    entries = _local(registry, "fpdb-phh-fixtures", "phh")
    (tmp_path / "phh").mkdir()
    (tmp_path / "phh" / "session.phhs").write_text(_phhs(GOOD_HAND, "variant = [", GOOD_HAND), encoding="utf-8")
    full = runner.run([runner.Selection("fpdb-phh-fixtures")], registry=entries, repository=tmp_path)
    (rejected,) = [record for record in full["cases"] if record["status"] == runner.REJECTED]

    replayed = runner.run([runner.Selection.parse(rejected["case"])], registry=entries, repository=tmp_path)

    assert replayed["cases"] == [rejected]
    assert runner.replay_command(rejected["case"]) == (
        "python -m tools.corpus.run --corpus 'fpdb-phh-fixtures:phh/session.phhs#2'"
    )
    with pytest.raises(fetch.CorpusError, match="no hand 9"):
        runner.run(
            [runner.Selection.parse("fpdb-phh-fixtures:phh/session.phhs#9")], registry=entries, repository=tmp_path
        )
    with pytest.raises(fetch.CorpusError, match="selects no phh file"):
        runner.run([runner.Selection.parse("fpdb-phh-fixtures:phh/missing.phh")], registry=entries, repository=tmp_path)


class _CrashingStars(PokerStars):
    """A converter with a bug that only shows on the second hand of a file."""

    calls = 0

    def processHand(self, handText):  # pylint: disable=invalid-name
        type(self).calls += 1
        if type(self).calls == 2:
            raise KeyError("street")
        return super().processHand(handText)


def test_an_unexpected_exception_is_a_crash_not_a_bad_hand(tmp_path, registry, config, monkeypatch):
    two_hands = (ROOT / WALK).read_text(encoding="utf-8").strip()
    (tmp_path / "hands" / "pokerstars").mkdir(parents=True)
    (tmp_path / "hands" / "pokerstars" / "two.txt").write_text(
        f"{two_hands}\n\n\n\n{two_hands}\n\n\n\n{two_hands}\n", encoding="utf-8"
    )
    monkeypatch.setattr("fpdb_3_legacy.parser_registry.get_parser_class", lambda room: _CrashingStars)
    monkeypatch.setattr(_CrashingStars, "calls", 0)
    entries = _local(registry, "fpdb-native-fixtures", "hands")

    report = runner.run(
        [runner.Selection("fpdb-native-fixtures")], registry=entries, repository=tmp_path, config=config
    )

    assert [(record["case"], record["status"], record["category"], record["reason"]) for record in report["cases"]] == [
        ("fpdb-native-fixtures:hands/pokerstars/two.txt#1", runner.READ, "", ""),
        ("fpdb-native-fixtures:hands/pokerstars/two.txt#2", runner.REJECTED, "crash", "'street'"),
    ]


def test_command_line_writes_the_report_and_fails_on_a_changed_hand(tmp_path, capsys):
    output = tmp_path / "report.json"

    assert runner.main(["--corpus", "fpdb-phh-fixtures", "--output", str(output)]) == 0
    assert "15 cases: 15 read, 0 skipped, 0 rejected" in capsys.readouterr().out

    baseline = json.loads(output.read_text(encoding="utf-8"))
    assert set(baseline["metrics"]) == {"elapsed_seconds", "cases_per_second", "peak_memory_bytes"}
    baseline["cases"][0]["digest"] = "0" * 16
    stale = tmp_path / "baseline.json"
    stale.write_text(runner.dumps(baseline), encoding="utf-8")

    assert runner.main(["--baseline", str(stale)]) == 1
    assert "CHANGED fpdb-phh-fixtures:tests/fixtures/phh/badugi.phh#1" in capsys.readouterr().out
    assert runner.main(["--baseline", str(output)]) == 0
    assert runner.main(["--corpus", "no-such-corpus"]) == 2


def test_seed_requires_a_limit(capsys):
    assert runner.main(["--corpus", "fpdb-phh-fixtures", "--seed", "7"]) == 2
    assert "--seed requires --limit" in capsys.readouterr().err


def test_baseline_verify_reproduces_the_seeded_selection(tmp_path, capsys):
    output = tmp_path / "seeded.json"

    assert runner.main(["--corpus", "fpdb-phh-fixtures", "--limit", "5", "--seed", "7", "--output", str(output)]) == 0
    capsys.readouterr()
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["sampling"] == {"method": "seeded", "seed": 7}
    assert len(report["cases"]) == 5

    assert runner.main(["--baseline", str(output)]) == 0
    assert "0 regressions, 0 changes" in capsys.readouterr().out


def test_digest_moves_when_hole_cards_change():
    """The shared fingerprint leaves private cards out; the runner's digest must not."""
    from types import SimpleNamespace  # noqa: PLC0415

    def hand(cards):
        return SimpleNamespace(
            handid=1,
            gametype={},
            players=[],
            board={},
            actions={},
            collectees={},
            totalpot=0,
            rake=0,
            holecards={"PREFLOP": {"alice": [set(), cards]}},
        )

    assert runner.hand_digest(hand(["Ks", "Kd"])) != runner.hand_digest(hand(["2s", "3d"]))
    assert runner.hand_digest(hand(["Ks", "Kd"])) == runner.hand_digest(hand(["Ks", "Kd"]))


def test_a_hash_inside_a_file_name_is_part_of_the_path():
    name = "tests/fixtures/pokertracker_ipoker_rooms/T#1192577340 - bob.txt"
    whole = runner.Selection.parse(f"fpdb-native-fixtures:{name}")
    assert (whole.path, whole.index) == (name, None)
    hand = runner.Selection.parse(f"fpdb-native-fixtures:{name}#2")
    assert (hand.path, hand.index) == (name, 2)
    assert str(hand) == f"fpdb-native-fixtures:{name}#2"


# -- the import and round-trip stages -------------------------------------------------


def test_the_round_trip_stage_matches_a_clean_hand(config):
    report = runner.run(
        [runner.Selection.parse("fpdb-native-fixtures:tests/fixtures/hands/betclic/plo_cash_2026.txt#8")],
        config=config,
        round_trip=True,
    )

    (case,) = report["cases"]
    assert case["roundtrip"] == runner.RT_MATCH
    assert case["roundtrip_detail"] == ""


def test_the_round_trip_stage_refuses_a_hand_phh_cannot_replay(config):
    """walk.txt has the big blind act before the small blind; PHH refuses that order."""
    report = runner.run([runner.Selection("fpdb-native-fixtures", WALK)], config=config, round_trip=True)

    (case,) = report["cases"]
    assert case["roundtrip"] == runner.RT_REFUSED
    assert "out of turn" in case["roundtrip_detail"]


def test_the_import_stage_verifies_every_read_hand_is_stored(config):
    report = runner.run([runner.Selection("fpdb-native-fixtures", WALK)], config=config, import_db=True)

    (case,) = report["cases"]
    assert case["import"] == runner.IMPORT_OK


def test_the_import_stage_detects_a_hand_present_in_two_files(tmp_path, registry, config):
    repository = tmp_path / "repo"
    repository.mkdir()
    shutil.copy(ROOT / "HUD_config.xml", repository / "HUD_config.xml")
    for name in ("a.txt", "b.txt"):
        target = repository / "hands" / "pokerstars" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / WALK, target)
    entries = _local(registry, "fpdb-native-fixtures", "hands")

    report = runner.run(
        [runner.Selection("fpdb-native-fixtures")],
        registry=entries,
        repository=repository,
        config=config,
        import_db=True,
    )

    outcomes = {record["case"]: record["import"] for record in report["cases"]}
    assert outcomes["fpdb-native-fixtures:hands/pokerstars/a.txt#1"] == runner.IMPORT_OK
    assert outcomes["fpdb-native-fixtures:hands/pokerstars/b.txt#1"] == runner.IMPORT_DUPLICATE


def test_the_stages_run_to_the_same_bytes_twice(config):
    selections = [runner.Selection("fpdb-native-fixtures", WALK), runner.Selection("fpdb-phh-fixtures")]

    first = runner.run(selections, config=config, import_db=True, round_trip=True)
    second = runner.run(selections, config=config, import_db=True, round_trip=True)

    assert runner.dumps(first) == runner.dumps(second)


def test_the_stages_leave_no_temporary_database_behind(config):
    import tempfile  # noqa: PLC0415

    before = set(Path(tempfile.gettempdir()).glob("fpdb-corpus-*"))
    runner.run([runner.Selection("fpdb-native-fixtures", WALK)], config=config, import_db=True, round_trip=True)
    after = set(Path(tempfile.gettempdir()).glob("fpdb-corpus-*"))

    assert after == before


def test_the_import_database_closes_its_connection_on_exit():
    """The throwaway database is closed before its directory is removed (#1212 CI).

    POSIX unlinks an open SQLite file happily, so the leaked connection only
    surfaced as a WinError 32 on the Windows CI; asserting the closed state
    pins it on every platform.
    """
    with runner.import_database(ROOT) as (_, db, folder):
        assert (folder / "corpus.sqlite3").exists()
        assert db.is_connected()

    assert db.connection is None
    assert not folder.exists()


def test_the_baseline_comparison_includes_the_stage_outcomes(config):
    selections = [runner.Selection("fpdb-native-fixtures", WALK)]
    staged = runner.run(selections, config=config, round_trip=True)
    plain = runner.run(selections, config=config)

    assert not runner.compare(staged, staged).failed
    assert runner.compare(staged, plain).failed


def test_the_baseline_comparison_fails_on_a_statistics_query_regression():
    baseline = {
        "cases": [],
        "stats": {"queries": [{"name": "metric:hands", "outcome": runner.STATS_OK}], "totals": {"error": 0}},
        "metrics": {"elapsed_seconds": 1.0, "cases_per_second": 1.0, "peak_memory_bytes": 100},
    }
    current = {
        "cases": [],
        "stats": {"queries": [{"name": "metric:hands", "outcome": runner.STATS_ERROR}], "totals": {"error": 1}},
        "metrics": {"elapsed_seconds": 2.0, "cases_per_second": 0.5, "peak_memory_bytes": 200},
    }

    comparison = runner.compare(baseline, current)

    assert comparison.failed
    assert any("stats metric:hands" in regression for regression in comparison.regressions)
    assert not comparison.changes

    compatible = {
        "cases": [],
        "stats": {
            "queries": [
                {"name": "metric:hands", "outcome": runner.STATS_OK},
                {"name": "metric:new-successful-query", "outcome": runner.STATS_OK},
            ],
            "totals": {"error": 0},
        },
    }
    assert not runner.compare(baseline, compatible).failed


def test_load_report_accepts_every_readable_schema(tmp_path):
    for schema in (1, 2, 3, 4, 5, 6, 7):
        path = tmp_path / f"v{schema}.json"
        path.write_text(json.dumps({"schema": schema, "cases": []}), encoding="utf-8")
        assert runner.load_report(path)["schema"] == schema

    future = tmp_path / "v8.json"
    future.write_text(json.dumps({"schema": 8, "cases": []}), encoding="utf-8")
    with pytest.raises(fetch.CorpusError):
        runner.load_report(future)


# -- reproducible walking ------------------------------------------------------------


def test_a_local_plan_walks_only_what_git_tracks(tmp_path, registry):
    """Gitignored local downloads under a corpus root cannot change a run's cases."""
    repository = tmp_path / "repo"
    source = repository / "corpus"
    source.mkdir(parents=True)
    (source / "tracked.txt").write_text("tracked\n", encoding="utf-8")
    (source / "untracked.txt").write_text("untracked\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=repository, check=True)
    subprocess.run(["git", "add", "corpus/tracked.txt"], cwd=repository, check=True)

    entries = _local(registry, "fpdb-native-fixtures", "corpus")
    plan = runner._plan(runner.Selection("fpdb-native-fixtures"), entries, repository, tmp_path / "cache", None)

    assert [name for name, _ in plan.files] == ["corpus/tracked.txt"]


def test_tracked_names_is_none_outside_a_worktree(tmp_path):
    assert runner._tracked_names(tmp_path) is None


def test_the_real_local_plan_walks_only_tracked_files(registry):
    """The regression net for working copies that hold gitignored downloads."""
    plan = runner._plan(runner.Selection("fpdb-native-fixtures"), registry, ROOT, fetch.cache_root(), None)
    tracked = runner._tracked_names(ROOT)

    assert tracked is not None
    assert plan.files
    assert all(name in tracked for name, _ in plan.files)


# -- the pokerkit differential stage ------------------------------------------------------


def test_the_pokerkit_stage_records_match_with_pokerkit(tmp_path, registry):
    pytest.importorskip("pokerkit", reason="PokerKit is an optional tool, not a dependency")
    entries = _local(registry, "fpdb-phh-fixtures", "phh")
    hands = tmp_path / "phh"
    hands.mkdir()
    (hands / "one.phh").write_text(GOOD_HAND, encoding="utf-8")

    report = runner.run([runner.Selection("fpdb-phh-fixtures")], registry=entries, repository=tmp_path, pokerkit=True)

    (record,) = report["cases"]
    assert record["status"] == runner.READ
    assert record["pokerkit"] == "match"
    assert record["pokerkit_detail"] == ""
    assert any(line.startswith("  pokerkit: match 1") for line in runner.summary_lines(report))


def test_the_pokerkit_stage_marks_missing_without_pokerkit(tmp_path, registry, monkeypatch):
    from fpdb_3_legacy import pokerkit_diff

    monkeypatch.setattr(pokerkit_diff, "available", lambda: False)
    entries = _local(registry, "fpdb-phh-fixtures", "phh")
    hands = tmp_path / "phh"
    hands.mkdir()
    (hands / "one.phh").write_text(GOOD_HAND, encoding="utf-8")

    report = runner.run([runner.Selection("fpdb-phh-fixtures")], registry=entries, repository=tmp_path, pokerkit=True)

    (record,) = report["cases"]
    assert record["pokerkit"] == "pokerkit-missing"


def test_the_pokerkit_stage_leaves_read_time_refusals_to_the_read_stage(tmp_path, registry):
    """A declaration the importer refuses is rejected at read time, before the
    differential stage runs: the stage compares hands both engines can read."""
    pytest.importorskip("pokerkit", reason="PokerKit is an optional tool, not a dependency")
    entries = _local(registry, "fpdb-phh-fixtures", "phh")
    hands = tmp_path / "phh"
    hands.mkdir()
    (hands / "one.phh").write_text(GOOD_HAND + "winnings = [0, 999]\n", encoding="utf-8")

    report = runner.run([runner.Selection("fpdb-phh-fixtures")], registry=entries, repository=tmp_path, pokerkit=True)

    (record,) = report["cases"]
    assert record["status"] == runner.REJECTED
    assert "collected from a pot of" in record["reason"]
    assert "pokerkit" not in record


def test_the_pokerkit_stage_classifies_a_native_export_refusal(config):
    """A native hand whose export PHH cannot represent records unsupported."""
    selection = [runner.Selection("fpdb-native-fixtures", "tests/fixtures/hands/pokerstars/holdem/5card_omaha.txt")]

    report = runner.run(selection, config=config, pokerkit=True)

    (record,) = report["cases"]
    assert record["status"] == runner.READ
    assert record["pokerkit"] == "unsupported"
    assert "four hole cards" in record["pokerkit_detail"]


def test_the_pokerkit_stage_classifies_a_native_hand(config):
    pytest.importorskip("pokerkit", reason="PokerKit is an optional tool, not a dependency")
    selection = [runner.Selection("fpdb-native-fixtures", WALK)]

    report = runner.run(selection, config=config, pokerkit=True)

    (record,) = report["cases"]
    assert record["pokerkit"] == "pokerkit-error"


def test_the_pokerkit_outcome_is_baseline_compared(tmp_path, registry, monkeypatch):
    from fpdb_3_legacy import pokerkit_diff

    entries = _local(registry, "fpdb-phh-fixtures", "phh")
    hands = tmp_path / "phh"
    hands.mkdir()
    (hands / "one.phh").write_text(GOOD_HAND, encoding="utf-8")
    selection = [runner.Selection("fpdb-phh-fixtures")]
    baseline = runner.run(selection, registry=entries, repository=tmp_path)

    monkeypatch.setattr(pokerkit_diff, "available", lambda: False)
    current = runner.run(selection, registry=entries, repository=tmp_path, pokerkit=True)

    comparison = runner.compare(baseline, current)
    assert comparison.failed
    assert any("pokerkit" in line for line in comparison.changes)


def test_the_pokerkit_stage_keeps_the_tournament_context(tmp_path, registry):
    """A tournament hand reads with its sidecar's context; the differential
    stage must pass that context through too, or rebuilding the hand from
    the text alone refuses it for want of tournament identity."""
    pytest.importorskip("pokerkit", reason="PokerKit is an optional tool, not a dependency")
    entries = _local(registry, "fpdb-phh-fixtures", "phh")
    hands = tmp_path / "phh"
    hands.mkdir()
    (hands / "wsop.phh").write_text(TOURNEY_HAND, encoding="utf-8")
    (hands / "wsop.tournament.toml").write_text(TOURNEY_SIDECAR, encoding="utf-8")

    report = runner.run([runner.Selection("fpdb-phh-fixtures")], registry=entries, repository=tmp_path, pokerkit=True)

    (record,) = report["cases"]
    assert record["status"] == runner.READ
    assert record["pokerkit"] == "match"
    assert record["pokerkit_detail"] == ""
