"""Stratified sampling and the peak-memory summary (#384 leftovers)."""

from __future__ import annotations

import json
import sys
import types
from dataclasses import replace
from pathlib import Path

import pytest

from tools.corpus import fetch
from tools.corpus import run as runner

ROOT = Path(__file__).resolve().parents[1]
GOOD_HAND = (ROOT / "tests" / "fixtures" / "phh" / "nl_holdem_heads_up.phh").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def registry():
    return fetch.load_registry()


def _local(registry, corpus_id: str, *sources: str) -> dict[str, fetch.Corpus]:
    """The registry with one checked-in entry pointed at other repository paths."""
    entries = dict(registry)
    entries[corpus_id] = replace(entries[corpus_id], source_urls=tuple(f"repository:{path}" for path in sources))
    return entries


def _stratified_corpus(tmp_path, registry, sizes: dict[str, int]):
    """A local PHH corpus with one top-level directory per stratum.

    ``sizes`` maps a stratum directory name to its file count; every file holds
    one good hand. File names are repository-relative, so each directory is its
    own first-name-component stratum.
    """
    entries = _local(registry, "fpdb-phh-fixtures", *sizes)
    for stratum, count in sizes.items():
        folder = tmp_path / stratum
        folder.mkdir()
        for index in range(count):
            (folder / f"{index:02d}.phh").write_text(GOOD_HAND, encoding="utf-8")
    return entries, [runner.Selection.parse("fpdb-phh-fixtures")]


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


def _per_stratum(report) -> dict[str, int]:
    """How many cases each stratum contributed, read from the case file names."""
    counts: dict[str, int] = {}
    for record in report["cases"]:
        stratum = record["case"].split(":", 1)[1].split("/", 1)[0]
        counts[stratum] = counts.get(stratum, 0) + 1
    return counts


# -- proportional allocation -----------------------------------------------------------


def test_stratified_sampling_allocates_proportionally_and_records_the_strata(tmp_path, registry):
    entries, selections = _stratified_corpus(tmp_path, registry, {"alpha": 7, "beta": 3})

    report = runner.run(selections, registry=entries, repository=tmp_path, limit=5, stratified=True)

    # Ideal quotas are 3.5 and 1.5; the leftover slot goes to the largest unmet
    # demand, ties broken by stratum name, so alpha wins the tie.
    assert _per_stratum(report) == {"alpha": 4, "beta": 1}
    assert [record["case"] for record in report["cases"]] == [
        "fpdb-phh-fixtures:alpha/00.phh#1",
        "fpdb-phh-fixtures:alpha/01.phh#1",
        "fpdb-phh-fixtures:alpha/02.phh#1",
        "fpdb-phh-fixtures:alpha/03.phh#1",
        "fpdb-phh-fixtures:beta/00.phh#1",
    ]
    assert report["sampling"] == {
        "method": "stratified",
        "seed": None,
        "strata": {
            "fpdb-phh-fixtures": {
                "alpha": {"files": 7, "sampled": 4},
                "beta": {"files": 3, "sampled": 1},
            }
        },
    }


def test_stratified_sampling_caps_at_the_stratum_size_and_redistributes(tmp_path, registry):
    entries, selections = _stratified_corpus(tmp_path, registry, {"alpha": 1, "beta": 2, "gamma": 7})

    report = runner.run(selections, registry=entries, repository=tmp_path, limit=8, stratified=True)

    # Ideal quotas 0.8 / 1.6 / 5.6: alpha caps at its single file, the tie
    # between beta and gamma goes to beta by name, and the sum stays exact.
    assert _per_stratum(report) == {"alpha": 1, "beta": 2, "gamma": 5}
    assert sum(count["sampled"] for count in report["sampling"]["strata"]["fpdb-phh-fixtures"].values()) == 8


def test_stratified_seeded_sampling_is_deterministic_and_keeps_the_proportions(tmp_path, registry):
    entries, selections = _stratified_corpus(tmp_path, registry, {"alpha": 7, "beta": 3})

    first = runner.run(selections, registry=entries, repository=tmp_path, limit=5, seed=7, stratified=True)
    again = runner.run(selections, registry=entries, repository=tmp_path, limit=5, seed=7, stratified=True)
    other = runner.run(selections, registry=entries, repository=tmp_path, limit=5, seed=8, stratified=True)

    assert runner.dumps(first) == runner.dumps(again)
    assert first["sampling"]["method"] == "stratified"
    assert first["sampling"]["seed"] == 7
    # The allocation depends only on the stratum sizes, so every seed keeps the
    # same per-stratum counts; only the drawn files move.
    assert _per_stratum(first) == _per_stratum(other) == {"alpha": 4, "beta": 1}
    assert [record["case"] for record in first["cases"]] != [record["case"] for record in other["cases"]]


def test_stratified_sampling_with_a_limit_covering_every_file_keeps_them_all(tmp_path, registry):
    entries, selections = _stratified_corpus(tmp_path, registry, {"alpha": 2, "beta": 1})

    report = runner.run(selections, registry=entries, repository=tmp_path, limit=10, stratified=True)

    assert len(report["cases"]) == 3
    assert report["sampling"]["strata"]["fpdb-phh-fixtures"] == {
        "alpha": {"files": 2, "sampled": 2},
        "beta": {"files": 1, "sampled": 1},
    }


def test_the_stratum_skips_the_wrapper_directories_common_to_the_selection(tmp_path, registry):
    entries = _local(registry, "fpdb-phh-fixtures", "wrap")
    data = tmp_path / "wrap" / "data"
    for stratum, count in (("alpha", 7), ("beta", 3)):
        folder = data / stratum
        folder.mkdir(parents=True)
        for index in range(count):
            (folder / f"{index:02d}.phh").write_text(GOOD_HAND, encoding="utf-8")
    (data / "famous.phh").write_text(GOOD_HAND, encoding="utf-8")

    report = runner.run(
        [runner.Selection.parse("fpdb-phh-fixtures:wrap")],
        registry=entries,
        repository=tmp_path,
        limit=5,
        stratified=True,
    )

    # Every name starts with wrap/data/: that wrapper is skipped, so the
    # strata are the directories below it plus the leaf file in "(root)".
    # Ideal quotas 3.18 / 1.36 / 0.45 over 11 files: floors 3 + 1 + 0, and
    # the leftover slot goes to the largest unmet demand, the root leaf.
    assert report["sampling"]["strata"] == {
        "fpdb-phh-fixtures:wrap": {
            "alpha": {"files": 7, "sampled": 3},
            "beta": {"files": 3, "sampled": 1},
            "(root)": {"files": 1, "sampled": 1},
        }
    }
    assert [record["case"] for record in report["cases"]] == [
        "fpdb-phh-fixtures:wrap/data/alpha/00.phh#1",
        "fpdb-phh-fixtures:wrap/data/alpha/01.phh#1",
        "fpdb-phh-fixtures:wrap/data/alpha/02.phh#1",
        "fpdb-phh-fixtures:wrap/data/beta/00.phh#1",
        "fpdb-phh-fixtures:wrap/data/famous.phh#1",
    ]


def test_files_at_the_base_root_form_the_root_stratum(tmp_path, registry):
    entries = _local(registry, "fpdb-phh-fixtures", "")
    (tmp_path / "one.phh").write_text(GOOD_HAND, encoding="utf-8")
    (tmp_path / "two.phh").write_text(GOOD_HAND, encoding="utf-8")
    nested = tmp_path / "nested"
    nested.mkdir()
    (nested / "three.phh").write_text(GOOD_HAND, encoding="utf-8")

    report = runner.run(
        [runner.Selection.parse("fpdb-phh-fixtures")],
        registry=entries,
        repository=tmp_path,
        limit=2,
        stratified=True,
    )

    # "one.phh" and "two.phh" have no slash and form the "(root)" stratum;
    # "nested/three.phh" is its own. Ideal quotas 1.33 / 0.67: the leftover
    # slot goes to the larger unmet demand, nested.
    assert report["sampling"]["strata"] == {
        "fpdb-phh-fixtures": {
            "(root)": {"files": 2, "sampled": 1},
            "nested": {"files": 1, "sampled": 1},
        }
    }


# -- command line and stored-header restore --------------------------------------------


def test_stratified_requires_a_limit(capsys):
    assert runner.main(["--corpus", "fpdb-phh-fixtures", "--stratified"]) == 2
    assert "--stratified requires --limit" in capsys.readouterr().err


def test_baseline_verify_reproduces_the_stratified_selection(tmp_path, capsys):
    output = tmp_path / "stratified.json"

    assert (
        runner.main(
            ["--corpus", "fpdb-phh-fixtures", "--limit", "5", "--seed", "7", "--stratified", "--output", str(output)]
        )
        == 0
    )
    capsys.readouterr()
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["sampling"]["method"] == "stratified"
    assert report["sampling"]["seed"] == 7
    assert "strata" in report["sampling"]

    # No --corpus and no --stratified: the selection, limit, seed and the
    # stratified method all come back from the stored header.
    assert runner.main(["--baseline", str(output)]) == 0
    assert "0 regressions, 0 changes" in capsys.readouterr().out


def test_resume_restores_the_stratified_method_and_completes_the_run(tmp_path, registry, monkeypatch):
    entries, selections = _stratified_corpus(tmp_path, registry, {"alpha": 7, "beta": 3})
    whole = runner.run(selections, registry=entries, repository=tmp_path, limit=5, seed=7, stratified=True)

    checkpoint = tmp_path / "partial.json"
    _crash_after(monkeypatch, 2)
    with pytest.raises(RuntimeError, match="simulated crash"):
        runner.run(
            selections, registry=entries, repository=tmp_path, limit=5, seed=7, stratified=True, checkpoint=checkpoint
        )
    monkeypatch.undo()

    resumed = runner.load_checkpoint(checkpoint)
    assert resumed.header["sampling"]["method"] == "stratified"
    report = runner.run(
        selections,
        registry=entries,
        repository=tmp_path,
        limit=5,
        seed=7,
        stratified=True,
        checkpoint=tmp_path / "final.json",
        resume=resumed,
    )

    assert report["cases"] == whole["cases"]
    assert report["sampling"] == whole["sampling"]
    assert report["resumed"] == {"from": str(checkpoint), "skipped_files": 2}


def test_an_unstratified_run_records_no_strata(tmp_path, registry):
    entries, selections = _stratified_corpus(tmp_path, registry, {"alpha": 7, "beta": 3})

    seeded = runner.run(selections, registry=entries, repository=tmp_path, limit=5, seed=7)
    first_n = runner.run(selections, registry=entries, repository=tmp_path, limit=5)

    assert seeded["sampling"] == {"method": "seeded", "seed": 7}
    assert first_n["sampling"] == {"method": "first-n", "seed": None}


# -- peak memory summary -----------------------------------------------------------------


def test_the_summary_prints_peak_memory_with_platform_units(capsys):
    assert runner.main(["--corpus", "fpdb-phh-fixtures", "--limit", "2"]) == 0

    out = capsys.readouterr().out
    assert "peak memory" in out
    line = next(line for line in out.splitlines() if line.startswith("peak memory"))
    assert "MiB" in line or "unavailable on this platform" in line


def test_peak_memory_normalizes_macos_bytes_and_linux_kibibytes(monkeypatch):
    fake = types.SimpleNamespace(
        RUSAGE_SELF=0,
        getrusage=lambda who: types.SimpleNamespace(ru_maxrss=2 * 1024 * 1024),
    )
    monkeypatch.setitem(sys.modules, "resource", fake)
    monkeypatch.setattr(sys, "platform", "darwin")
    assert runner._peak_memory_text() == "2.0 MiB (darwin ru_maxrss)"

    fake.getrusage = lambda who: types.SimpleNamespace(ru_maxrss=2048)
    monkeypatch.setattr(sys, "platform", "linux")
    assert runner._peak_memory_text() == "2.0 MiB (linux ru_maxrss)"


def test_peak_memory_is_reported_unavailable_without_getrusage(monkeypatch):
    # A None entry in sys.modules makes the import raise ImportError, which is
    # what Windows does for the resource module.
    monkeypatch.setitem(sys.modules, "resource", None)
    assert runner._peak_memory_text() == "unavailable on this platform"


def test_the_report_bytes_carry_no_memory_figure(tmp_path, registry):
    entries, selections = _stratified_corpus(tmp_path, registry, {"alpha": 2, "beta": 1})

    report = runner.run(selections, registry=entries, repository=tmp_path, limit=2, stratified=True)

    assert "memory" not in runner.dumps(report)
    assert "rss" not in runner.dumps(report)
