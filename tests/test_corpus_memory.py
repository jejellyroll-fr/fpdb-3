"""The corpus runner's memory does not grow with the number of cases (#1534)."""

from __future__ import annotations

import contextlib
import functools
import io
import json
import os
import tracemalloc
from dataclasses import replace
from pathlib import Path

import pytest

from tools.corpus import fetch, report_file
from tools.corpus import run as runner
from tools.corpus.case_store import CaseStore, Parsed

ROOT = Path(__file__).resolve().parents[1]
CORPUS = "fpdb-phh-fixtures"
GOOD_HAND = (ROOT / "tests/fixtures/phh/nl_holdem_heads_up.phh").read_text(encoding="utf-8")
WALK = ROOT / "tests/fixtures/hands/pokerstars/holdem/walk.txt"


@pytest.fixture
def corpus(tmp_path, monkeypatch):
    """A PHH corpus of the test's own under tmp_path/phh, which main() runs."""
    registry = dict(fetch.load_registry())
    registry[CORPUS] = replace(registry[CORPUS], source_urls=("repository:phh",))
    monkeypatch.setattr(fetch, "load_registry", lambda: registry)
    monkeypatch.setattr(runner, "run", functools.partial(runner.run, repository=tmp_path))
    folder = tmp_path / "phh"
    folder.mkdir()
    return folder


def _malformed(path: Path, hands: int) -> None:
    """A .phhs of hands without a variant: the cheapest cases there are.

    They are valid TOML on purpose: a TOML error is a reference cycle, so how many of them
    are alive at once would depend on when the garbage collector runs.
    """
    path.write_text("".join(f"[{number}]\nhand = {number}\n" for number in range(1, hands + 1)), encoding="utf-8")


def _main(*arguments: object) -> int:
    with contextlib.redirect_stdout(io.StringIO()):
        return runner.main([str(argument) for argument in arguments])


def _peak(*arguments: object) -> int:
    tracemalloc.start()
    try:
        assert _main(*arguments) == 0
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


@pytest.mark.parametrize("mode", ["run", "baseline", "resume"])
def test_memory_per_case_is_bounded(tmp_path, corpus, mode):
    """From the first hand to the last byte of the report, for one file of many hands.

    The PHH reader remembers the hand names of a file, about 100 bytes each; a
    case held in memory costs over a kilobyte.
    """
    output = tmp_path / "report.json"
    peaks = []
    sizes = (1000, 5000)
    for hands in sizes:
        _malformed(corpus / "big.phhs", hands)
        arguments = ["--corpus", CORPUS, "--output", output]
        if mode != "run":
            assert _main(*arguments) == 0
            arguments += [f"--{mode}", output]
        peaks.append(_peak(*arguments))
        assert len(runner.load_report(output)["cases"]) == hands

    assert (peaks[1] - peaks[0]) / (sizes[1] - sizes[0]) < 400


def test_a_run_can_replace_the_baseline_it_is_compared_with(tmp_path, corpus, capsys):
    (corpus / "a.phhs").write_text(f"[1]\n{GOOD_HAND}\n[2]\nvariant = \n", encoding="utf-8")
    stored = tmp_path / "baseline.json"
    assert _main("--corpus", CORPUS, "--output", stored) == 0
    first = json.loads(stored.read_text(encoding="utf-8"))["cases"]
    (corpus / "a.phhs").write_text(f"[1]\nvariant = \n[2]\n{GOOD_HAND}\n[3]\n{GOOD_HAND}\n", encoding="utf-8")

    assert runner.main(["--baseline", str(stored), "--output", str(stored)]) == 1

    lines = capsys.readouterr().out.splitlines()
    assert "Baseline: 1 regressions, 0 changes, 1 improvements, 1 new cases" in lines
    current = json.loads(stored.read_text(encoding="utf-8"))["cases"]
    # What main() prints from the store is what the in-memory comparison says.
    expected = runner.compare({"cases": first}, {"cases": current}).lines()
    assert lines[-len(expected) :] == expected


def test_a_failed_write_leaves_the_checkpoint(tmp_path, corpus, monkeypatch):
    for name in ("a.phh", "b.phh"):
        (corpus / name).write_text(GOOD_HAND, encoding="utf-8")
    output = tmp_path / "report.json"

    def full_disk(*_arguments):
        raise OSError("No space left on device")

    with monkeypatch.context() as patch:
        patch.setattr(report_file.shutil, "copyfileobj", full_disk)
        with pytest.raises(OSError, match="No space left"):
            _main("--corpus", CORPUS, "--output", output)

    assert len(runner.load_checkpoint(output).markers) == 2
    assert sorted(path.name for path in tmp_path.iterdir()) == ["phh", "report.json"]
    assert _main("--resume", output, "--output", output) == 0
    assert json.loads(output.read_text(encoding="utf-8"))["resumed"]["skipped_files"] == 2


def test_an_output_link_is_written_through(tmp_path, corpus):
    (corpus / "a.phh").write_text(GOOD_HAND, encoding="utf-8")
    target = tmp_path / "target.json"
    link = tmp_path / "link.json"
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("symbolic links are not available")

    assert _main("--corpus", CORPUS, "--output", link) == 0

    assert link.is_symlink()
    assert len(json.loads(target.read_text(encoding="utf-8"))["cases"]) == 1


def test_a_planted_link_is_not_written_through(tmp_path, monkeypatch):
    """In a shared directory, another user may guess the name of the partial file."""
    victim = tmp_path / "victim.txt"
    victim.write_text("untouched", encoding="utf-8")
    monkeypatch.setattr(report_file.secrets, "token_hex", lambda _size: "guessed")
    planted = tmp_path / ".report.json.guessed.partial"
    try:
        planted.symlink_to(victim)
    except OSError:
        pytest.skip("symbolic links are not available")

    with pytest.raises(FileExistsError):
        report_file.write_report(tmp_path / "report.json", {"cases": []}, dict)

    assert victim.read_text(encoding="utf-8") == "untouched"
    assert planted.is_symlink()


@pytest.mark.skipif(os.name == "nt", reason="POSIX permissions")
def test_a_replaced_report_keeps_its_permissions(tmp_path):
    output = tmp_path / "report.json"
    output.write_text("{}", encoding="utf-8")
    output.chmod(0o600)

    report_file.write_report(output, {"cases": []}, dict)

    assert output.stat().st_mode & 0o777 == 0o600
    assert json.loads(output.read_text(encoding="utf-8"))["cases"] == []


@pytest.mark.skipif(not Path("/dev/fd").is_dir(), reason="no /dev/fd")
def test_a_report_can_go_to_a_pipe(tmp_path, monkeypatch):
    # Linux resolves /dev/fd/N to a name such as /proc/1/fd/pipe:[2], which does not exist.
    monkeypatch.setattr(Path, "resolve", lambda _path, **_options: tmp_path / "proc" / "pipe:[2]")
    reader, writer = os.pipe()
    with open(reader, encoding="utf-8") as received:
        try:
            report_file.write_report(Path(f"/dev/fd/{writer}"), {"cases": [_record("a")]}, dict)
        finally:
            os.close(writer)
        assert json.load(received)["cases"] == [_record("a")]


def test_a_private_import_is_redacted(tmp_path):
    folder = tmp_path / "private" / "PokerStars"
    folder.mkdir(parents=True)
    for name in ("one.txt", "two.txt"):
        (folder / name).write_bytes(WALK.read_bytes())

    report = runner.run([], cache=tmp_path / "cache", directory=folder.parent, import_db=True)

    outcomes = {case["import"] for case in report["cases"] if case["status"] == runner.READ}
    assert outcomes == {runner.IMPORT_OK, runner.IMPORT_DUPLICATE}
    assert all(case["hand"] == "" for case in report["cases"])
    # The detail names the other file: it is replaced, never shared.
    assert "already stored from" not in runner.dumps(report)


# -- the store --------------------------------------------------------------------------


def _record(case_id: str, **values: object) -> dict[str, object]:
    return {"case": case_id, "status": "read", "category": "", "reason": "", **values}


def test_the_store_sorts_like_the_report_and_keeps_the_first_case():
    names = ["b", "a", "\u00e9", "Z", "\U0001f0a1", "\uffff", "a\udce9"]  # the last is no valid Unicode
    keys = [("c", name, index) for name in names for index in (10, 2)]
    with CaseStore() as store:
        for corpus_id, name, index in keys:
            assert store.add(f"{corpus_id}:{name}#{index}", (corpus_id, name, index), _record(name, index=index))
        assert not store.add("c:b#10", ("c", "b", 10), _record("again"))

        assert [("c", record["case"], record["index"]) for record in store] == sorted(keys)
        assert [file for file, _, _ in store.rows()] == [key[:2] for key in sorted(keys)]
        assert len(store) == len(keys)


def test_the_store_lets_the_import_stage_update_every_page(monkeypatch):
    monkeypatch.setattr("tools.corpus.case_store.PAGE", 2)
    with CaseStore() as store:
        for index in (3, 1, 2, 5, 4):
            parsed = None if index == 2 else Parsed("Room", str(index), 6, 12)
            store.add(f"c:f#{index}", ("c", "f", index), _record(f"c:f#{index}"), parsed=parsed)

        seen = []
        for row in store.parsed_cases():
            seen.append(row.parsed.store_id)
            store.update(row.seq, {**row.record, "import": "ok"})

        assert seen == ["3", "1", "5", "4"]  # the order they were met in, not the report's
        assert [record.get("import") for record in store] == ["ok", None, "ok", "ok", "ok"]
        assert store.first_file("Room", "1", "f") is None
        assert store.first_file("Room", "1", "g") == "f"


# -- report files -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "cases", [[], [_record("c:f#1", reason="line\u2028break \u20ac")], [_record("a"), _record("b")]]
)
def test_a_report_reads_back_whatever_its_layout(tmp_path, cases):
    report = {"schema": runner.SCHEMA_VERSION, "totals": {"cases": len(cases)}, "cases": cases}
    path = tmp_path / "report.json"
    for text in (runner.dumps(report), json.dumps(report), json.dumps(report, indent=2), json.dumps(report, indent=4)):
        assert json.loads(text) == report
        path.write_text(text, encoding="utf-8")
        loaded = runner.load_report(path)
        assert {**loaded, "cases": list(loaded["cases"])} == report
        assert len(loaded["cases"]) == len(cases)


def test_only_the_runner_s_own_layout_is_streamed(tmp_path):
    report = {"schema": runner.SCHEMA_VERSION, "cases": [_record("a"), _record("b")]}
    path = tmp_path / "report.json"
    path.write_text(runner.dumps(report), encoding="utf-8")
    assert isinstance(runner.load_report(path)["cases"], report_file.StoredRecords)


@pytest.mark.parametrize(
    "damage", [lambda text: text[:-6], lambda text: text.replace('"b"', '"b', 1), lambda text: text + "{"]
)
def test_a_damaged_report_is_refused_before_the_run(tmp_path, damage):
    path = tmp_path / "report.json"
    path.write_text(damage(runner.dumps({"schema": 7, "cases": [_record("a"), _record("b")]})), encoding="utf-8")
    with pytest.raises(fetch.CorpusError, match="Cannot read corpus report"):
        runner.load_report(path)
