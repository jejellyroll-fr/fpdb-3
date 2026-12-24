"""Corruption probe tests (#380).

PokerKit is not a dependency of fpdb, so the whole module skips without it -- the
probe needs the reference engine to classify anything. Run from the repository root
with PokerKit installed:

    uv run --no-project --with pokerkit python -m pytest tests/test_corruption_probe.py
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools.corpus import corruption_probe as probe

pokerkit = pytest.importorskip("pokerkit", reason="PokerKit is an optional tool, not a dependency")

# A three-handed hold'em hand both engines play to the same result. Preflop p3
# raises to 6, the small blind p1 folds (their post stands alone in the pot), the
# big blind p2 calls; the turn bet of 10 is called; at the showdown p2's pair of
# queens beats p3's pair of jacks (both cards shown). The pot is 33, won by p2.
# The folding small blind is what makes the blind-altered class applicable.
HAND_WINNINGS = """
variant = "NT"
antes = [0, 0, 0]
blinds_or_straddles = [1, 2, 0]
min_bet = 2
starting_stacks = [100, 100, 100]
actions = [
  "d dh p1 AsKs",
  "d dh p2 QhQd",
  "d dh p3 JdTc",
  "p3 cbr 6",
  "p1 f",
  "p2 cc",
  "d db Kc3d4h",
  "p2 cc",
  "p3 cc",
  "d db 9s",
  "p2 cbr 10",
  "p3 cc",
  "d db Jc",
  "p2 cc",
  "p3 cc",
  "p2 sm -",
  "p3 sm -",
]
winnings = [0, 33, 0]
"""

# The same hand declaring finishing stacks instead of winnings: p1 ends at 99,
# p2 at 117, p3 at 84. Measured to classify match, so the stack classes have a
# hand to bite on.
HAND_STACKS = HAND_WINNINGS.replace("winnings = [0, 33, 0]", "finishing_stacks = [99, 117, 84]")

# Catch classes applicable to the winnings-declaring hand (measured): the stack
# classes skip there, the informational classes are recorded without judgment,
# everything else is caught.
WINNINGS_HAND_CAUGHT = {
    "winnings-inflated",
    "winnings-misattributed",
    "action-dropped",
    "action-duplicated",
    "blind-altered",
}


def _record(hand: str, hand_id: str = "test:hand") -> dict:
    return {"id": hand_id, **probe.probe_hand(hand)}


def test_the_synthetic_hands_are_original_match() -> None:
    """The probe only bites on hands the chain already agrees on."""
    for hand in (HAND_WINNINGS, HAND_STACKS):
        record = probe.probe_hand(hand)
        assert record["original"] == "match"
        assert record["fidelity"] == "faithful"
        assert "skipped" not in record


def test_every_applicable_catch_class_is_caught_on_the_winnings_hand() -> None:
    record = probe.probe_hand(HAND_WINNINGS)
    caught = {
        name
        for name in probe.CATCH_CLASSES
        if record["classes"][name]["outcome"] not in ("match", "skipped")
    }
    assert caught == WINNINGS_HAND_CAUGHT
    # The stack classes do not apply: the hand declares winnings, not finishing
    # stacks, and a starting-stack bump leaves such a document consistent.
    assert record["classes"]["finishing-stacks-altered"]["outcome"] == "skipped"
    assert record["classes"]["starting-stack-altered"]["outcome"] == "skipped"


def test_the_stack_classes_are_caught_on_the_stacks_hand() -> None:
    record = probe.probe_hand(HAND_STACKS)
    assert record["classes"]["finishing-stacks-altered"]["outcome"] != "match"
    assert record["classes"]["starting-stack-altered"]["outcome"] != "match"
    # The winnings classes do not apply: the hand declares finishing stacks.
    assert record["classes"]["winnings-inflated"]["outcome"] == "skipped"
    assert record["classes"]["winnings-misattributed"]["outcome"] == "skipped"


def test_the_controls_pass_on_both_hands() -> None:
    for hand in (HAND_WINNINGS, HAND_STACKS):
        record = probe.probe_hand(hand)
        assert record["classes"]["noop-rerender"]["outcome"] == "match"
        assert record["classes"]["consistent-mutation"]["outcome"] == "match"


def test_the_informational_classes_are_recorded_without_judgment() -> None:
    record = probe.probe_hand(HAND_WINNINGS)
    for name in probe.INFORMATIONAL_CLASSES:
        assert name in record["classes"]
    summary = probe.summarize([_record(HAND_WINNINGS)], probe.ALL_CLASSES)
    for name in probe.INFORMATIONAL_CLASSES:
        bucket = summary["classes"][name]
        assert sum(bucket["outcomes"].values()) == 1
        assert "missed" not in bucket


def test_a_blind_comparator_is_reported_as_missing_everything(monkeypatch: pytest.MonkeyPatch) -> None:
    """Red-on-base proof for the probe itself: against a chain that always says
    match, every applicable catch class must be reported as a missed detection."""
    from fpdb_3_legacy import pokerkit_diff

    monkeypatch.setattr(pokerkit_diff, "diff_hand", lambda text, tournament=None: {"outcome": "match", "detail": ""})
    record = _record(HAND_WINNINGS)
    summary = probe.summarize([record], probe.ALL_CLASSES)
    for name in probe.CATCH_CLASSES:
        bucket = summary["classes"][name]
        if bucket["skipped"]:
            continue
        assert bucket["missed"] == ["test:hand"], name
        assert bucket["caught"] == 0
    for name in probe.CONTROL_CLASSES:
        assert summary["classes"][name]["control-pass"] == 1
        assert summary["classes"][name]["control-fail"] == []


def test_the_fidelity_gate_excludes_a_hand_whose_rerender_changes_the_outcome(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fpdb_3_legacy import pokerkit_diff

    real_diff_hand = pokerkit_diff.diff_hand

    def unfaithful(text: str, _tournament=None) -> dict:
        if text == HAND_WINNINGS:
            return real_diff_hand(text)
        return {"outcome": "divergence", "detail": {"field": "payoffs"}}

    monkeypatch.setattr(pokerkit_diff, "diff_hand", unfaithful)
    record = probe.probe_hand(HAND_WINNINGS)
    assert record["skipped"] == "renderer-unfaithful"
    assert not record["classes"]
    summary = probe.summarize([{"id": "test:hand", **record}], probe.ALL_CLASSES)
    assert summary["renderer-unfaithful"] == 1
    assert summary["probed"] == 0


def test_a_hand_the_chain_already_refuses_is_not_probed() -> None:
    refused = HAND_WINNINGS.replace("winnings = [0, 33, 0]", "winnings = [0, 99, 0]")
    record = probe.probe_hand(refused)
    assert record["original"] == "fpdb-refused"
    assert record["skipped"] == "original-not-match"
    summary = probe.summarize([{"id": "test:hand", **record}], probe.ALL_CLASSES)
    assert summary["skipped-original"] == 1
    assert summary["probed"] == 0


def test_a_crash_of_fpdb_does_not_count_as_a_detection() -> None:
    record = {"id": "test:hand", "classes": {"action-dropped": {"outcome": "fpdb-error", "detail": "KeyError: 1"}}}

    summary = probe.summarize([record], ("action-dropped",))

    assert summary["classes"]["action-dropped"]["missed"] == ["test:hand"]
    assert summary["classes"]["action-dropped"]["caught"] == 0


def test_a_malformed_original_is_classified_not_raised() -> None:
    """An invalid-TOML original must not abort the sample: the chain classifies
    it (pokerkit-error here) and the probe records original-not-match instead
    of raising TOMLDecodeError before the original-outcome gate."""
    record = probe.probe_hand('variant = "NT"\nthis is not valid toml [[[\n')
    assert record["original"] == "pokerkit-error"
    assert record["skipped"] == "original-not-match"
    assert not record["classes"]


def test_main_survives_a_malformed_file_in_the_selection(tmp_path: Path) -> None:
    """One malformed file must not discard the sample: the report is still
    written, with the malformed hand recorded as original-not-match."""
    (tmp_path / "a.phh").write_text(HAND_WINNINGS, encoding="utf-8")
    (tmp_path / "bad.phh").write_text('variant = "NT"\nthis is not valid toml [[[\n', encoding="utf-8")
    output = tmp_path / "report.json"

    exit_code = probe.main(["--corpus", str(tmp_path), "--output", str(output)])

    assert exit_code == 0
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["summary"]["probed"] == 1
    assert report["summary"]["skipped-original"] == 1
    skipped = [record for record in report["records"] if record.get("skipped") == "original-not-match"]
    assert len(skipped) == 1


def test_main_probes_a_directory_and_exits_zero_when_everything_is_caught(tmp_path: Path) -> None:
    (tmp_path / "a.phh").write_text(HAND_WINNINGS, encoding="utf-8")
    (tmp_path / "b.phh").write_text(HAND_STACKS, encoding="utf-8")
    output = tmp_path / "report.json"

    exit_code = probe.main(["--corpus", str(tmp_path), "--output", str(output)])

    assert exit_code == 0
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["summary"]["probed"] == 2
    assert report["summary"]["skipped-original"] == 0
    assert report["summary"]["renderer-unfaithful"] == 0
    for name in probe.CATCH_CLASSES:
        bucket = report["summary"]["classes"][name]
        assert bucket["missed"] == [], name
        assert bucket["caught"] + bucket["skipped"] == 2, name
    for name in probe.CONTROL_CLASSES:
        assert report["summary"]["classes"][name]["control-pass"] == 2
        assert report["summary"]["classes"][name]["control-fail"] == []
    for name in probe.INFORMATIONAL_CLASSES:
        assert sum(report["summary"]["classes"][name]["outcomes"].values()) == 2


def test_main_exits_one_when_a_comparator_misses(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from fpdb_3_legacy import pokerkit_diff

    (tmp_path / "a.phh").write_text(HAND_WINNINGS, encoding="utf-8")
    monkeypatch.setattr(pokerkit_diff, "diff_hand", lambda text, tournament=None: {"outcome": "match", "detail": ""})

    exit_code = probe.main(["--corpus", str(tmp_path)])

    assert exit_code == 1


def test_main_exits_two_on_usage_errors(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from fpdb_3_legacy import pokerkit_diff

    monkeypatch.setattr(pokerkit_diff, "available", lambda: False)
    assert probe.main(["--corpus", str(tmp_path)]) == 2
    monkeypatch.setattr(pokerkit_diff, "available", lambda: True)
    assert probe.main(["--corpus", str(tmp_path), "--classes", "bogus"]) == 2
    assert probe.main(["--corpus", str(tmp_path / "missing")]) == 2
