"""The corpus runner's replay stage (#384): frame contexts per read hand.

With ``--replay`` every read hand is derived (``Hand.totalPot()`` then
``DerivedStats.getStats()``, the import path's order) and run through the
Replayer's own timeline with no widget; the case records the outcome and the
frame counts. The #984 contract's diagnostics are recorded as data, never
judged. These tests use inline corpora; the fixtures under tests/fixtures/phh
feed the corpus baseline and are never added to.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from tools.corpus import fetch
from tools.corpus import run as runner

ROOT = Path(__file__).resolve().parents[1]
PHH_FIXTURES = ROOT / "tests" / "fixtures" / "phh"
WALK = "tests/fixtures/hands/pokerstars/holdem/walk.txt"
GOOD_HAND = (PHH_FIXTURES / "nl_holdem_heads_up.phh").read_text(encoding="utf-8")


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


def _one_hand_corpus(tmp_path, registry, name="one.phh", text=GOOD_HAND):
    entries = _local(registry, "fpdb-phh-fixtures", "phh")
    hands = tmp_path / "phh"
    hands.mkdir(exist_ok=True)
    (hands / name).write_text(text, encoding="utf-8")
    return entries


def _five_hand_corpus(tmp_path, registry):
    """A local PHH corpus of five one-hand files, a.phh through e.phh."""
    entries = _local(registry, "fpdb-phh-fixtures", "phh")
    (tmp_path / "phh").mkdir()
    for name in ("a.phh", "b.phh", "c.phh", "d.phh", "e.phh"):
        (tmp_path / "phh" / name).write_text(GOOD_HAND, encoding="utf-8")
    return entries, [runner.Selection.parse("fpdb-phh-fixtures:phh")]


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


def test_the_replay_stage_records_frame_contexts(tmp_path, registry):
    entries = _one_hand_corpus(tmp_path, registry)

    report = runner.run([runner.Selection("fpdb-phh-fixtures")], registry=entries, repository=tmp_path, replay=True)

    (record,) = report["cases"]
    assert record["status"] == runner.READ
    assert record["replay"] == runner.REPLAY_OK
    detail = json.loads(record["replay_detail"])
    assert detail["frames"] > 0
    assert detail["phases"].get("terminal") == 1
    assert isinstance(detail["diagnostics"], dict)
    assert any(line.startswith("  replay: ok 1") for line in runner.summary_lines(report))


def test_the_replay_stage_records_a_build_crash_as_a_finding(tmp_path, registry, monkeypatch):
    """A crash inside the replay build is recorded on the case, not raised: the
    run completes and the finding stays visible in the report."""
    from fpdb_3_legacy.GuiReplayer import GuiReplayer

    def crashing(*args, **kwargs):
        raise RuntimeError("simulated replay crash")

    monkeypatch.setattr(GuiReplayer, "_build_replay_model", crashing)
    entries = _one_hand_corpus(tmp_path, registry)

    report = runner.run([runner.Selection("fpdb-phh-fixtures")], registry=entries, repository=tmp_path, replay=True)

    (record,) = report["cases"]
    assert record["status"] == runner.READ
    assert record["replay"] == runner.REPLAY_ERROR
    assert "simulated replay crash" in record["replay_detail"]


def test_the_replay_stage_leaves_read_time_refusals_to_the_read_stage(tmp_path, registry):
    """A hand the reader refuses never reaches the replay stage: the rejected
    case carries no replay keys, exactly like the other opt-in stages."""
    entries = _one_hand_corpus(tmp_path, registry, text=GOOD_HAND + "winnings = [0, 999]\n")

    report = runner.run([runner.Selection("fpdb-phh-fixtures")], registry=entries, repository=tmp_path, replay=True)

    (record,) = report["cases"]
    assert record["status"] == runner.REJECTED
    assert "replay" not in record


def test_the_replay_stage_is_absent_without_the_flag(tmp_path, registry):
    entries = _one_hand_corpus(tmp_path, registry)

    report = runner.run([runner.Selection("fpdb-phh-fixtures")], registry=entries, repository=tmp_path)

    (record,) = report["cases"]
    assert "replay" not in record
    assert "replay_detail" not in record


def test_the_replay_outcome_is_baseline_compared(tmp_path, registry, monkeypatch):
    from fpdb_3_legacy.GuiReplayer import GuiReplayer

    entries = _one_hand_corpus(tmp_path, registry)
    selection = [runner.Selection("fpdb-phh-fixtures")]
    baseline = runner.run(selection, registry=entries, repository=tmp_path, replay=True)

    def crashing(*args, **kwargs):
        raise RuntimeError("simulated replay crash")

    monkeypatch.setattr(GuiReplayer, "_build_replay_model", crashing)
    current = runner.run(selection, registry=entries, repository=tmp_path, replay=True)

    comparison = runner.compare(baseline, current)
    assert comparison.failed
    assert any("replay" in line for line in comparison.changes)


def test_the_replay_stage_classifies_a_native_hand(config):
    """The native read path derives and replays too, not only the PHH path."""
    report = runner.run([runner.Selection("fpdb-native-fixtures", WALK)], config=config, replay=True)

    (record,) = report["cases"]
    assert record["status"] == runner.READ
    assert record["replay"] == runner.REPLAY_OK
    assert json.loads(record["replay_detail"])["frames"] > 0


def test_resume_carries_replay_outcomes(tmp_path, registry, monkeypatch):
    """A replay run interrupted mid-way resumes with the replay keys intact:
    the checkpoint records and Case.from_record carry them through."""
    entries, selections = _five_hand_corpus(tmp_path, registry)
    whole = runner.run(selections, registry=entries, repository=tmp_path, replay=True)

    checkpoint = tmp_path / "partial.json"
    _crash_after(monkeypatch, 2)
    with pytest.raises(RuntimeError, match="simulated crash"):
        runner.run(selections, registry=entries, repository=tmp_path, checkpoint=checkpoint, replay=True)
    monkeypatch.undo()

    resumed = runner.load_checkpoint(checkpoint)
    assert all("replay" in record for record in resumed.records)
    report = runner.run(selections, registry=entries, repository=tmp_path, resume=resumed, replay=True)

    assert report["cases"] == whole["cases"]
