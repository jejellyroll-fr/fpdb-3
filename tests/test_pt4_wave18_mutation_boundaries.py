"""Additional independent boundary cases for the Wave 18 audit helpers."""

import pytest

from tools.pt4_betting_oracle import Action, reconstruct
from tools.pt4_fold_threebet_support import project_leaves
from tools.pt4_fourbet_certification import DecisionObservation, Flags, RaiseLayer, candidate_layer_union, compare
from tools.pt4_residual_review import classify
from tools.pt4_top20_live import _position


def test_raise_to_uses_total_contribution():
    decisions = reconstruct(
        {"sb": 100, "bb": 100, "other": 100},
        [Action("sb", "blind", 5), Action("bb", "blind", 10), Action("sb", "raise", 30), Action("other", "call")],
        big_blind=10,
    )
    assert decisions[-1].current_bet == 30
    assert decisions[-1].last_full_raise == 20
    assert decisions[-1].min_raise_to == 50


@pytest.mark.parametrize("layer", [RaiseLayer.FIVE, RaiseLayer.SIX, RaiseLayer.SEVEN_PLUS])
def test_each_higher_layer_independently_visible(layer):
    no, yes = Flags(False, False), Flags(True, True)
    layers = {key: no for key in RaiseLayer}
    layers[layer] = yes
    assert candidate_layer_union(layers) == yes


def test_later_decision_is_retained():
    no, yes = Flags(False, False), Flags(True, True)
    rows = [
        DecisionObservation("hand", "first", no, no, no, no),
        DecisionObservation("hand", "second", yes, yes, no, yes),
    ]
    assert compare(rows)["rows"]["hand"]["native"] == yes


def test_missing_source_cannot_be_certified():
    decision = reconstruct({"a": 100, "b": 100}, [Action("a", "fold")], big_blind=1)[0]
    assert (
        classify(decision, alignment_verified=True, source_verified=False, profile_verified=True).legal_state
        == "MISSING_SOURCE_DATA"
    )


def test_fold_opportunity_does_not_require_a_four_bet():
    # A caller facing a shove can have a fold decision even with no raise available.
    assert project_leaves("C", True).opportunities == 1
    assert project_leaves("F", True).events == 1


def test_blinds_are_distinct():
    assert _position("8", "B") == "BB"
    assert _position("9", "S") == "SB"
    assert _position("8", "S") == "UNMAPPED"


def test_opponent_with_only_call_price_cannot_respond_to_raise():
    decision = reconstruct({"a": 100, "b": 10}, [Action("a", "call")], big_blind=10)[0]
    assert not decision.responsive_opponent
    assert not decision.can_raise


def test_mutation_workers_do_not_reuse_stale_bytecode(tmp_path):
    import os
    import py_compile

    from tools.pt4_wave18_mutations import run_tests

    source = tmp_path / "probe.py"
    source.write_text("VALUE = 1\n", encoding="utf-8")
    os.utime(source, (1700000000, 1700000000))
    (tmp_path / "test_probe.py").write_text(
        "from probe import VALUE\n\ndef test_value():\n    assert VALUE == 1\n", encoding="utf-8"
    )
    assert run_tests(tmp_path, "test_probe.py") == "SURVIVED"
    assert not list(tmp_path.rglob("*.pyc"))
    py_compile.compile(str(source), doraise=True)
    source.write_text("VALUE = 2\n", encoding="utf-8")
    os.utime(source, (1700000000, 1700000000))
    assert run_tests(tmp_path, "test_probe.py") == "KILLED"


def test_mutation_timeout_cleans_parent_owned_cache(tmp_path, monkeypatch):
    from pathlib import Path
    from unittest.mock import Mock

    from tools import pt4_wave18_mutations as mutations

    reader, writer, process, context = Mock(), Mock(), Mock(), Mock()
    reader.poll.return_value = False
    process.is_alive.return_value = True
    context.Pipe.return_value = reader, writer
    cache_paths = []

    def make_process(*, target, args):
        assert target is mutations._pytest_worker
        cache_paths.append(Path(args[-1]))
        assert cache_paths[-1].is_dir()
        return process

    context.Process.side_effect = make_process
    monkeypatch.setattr(mutations.multiprocessing, "get_context", lambda _: context)
    assert mutations.run_tests(tmp_path, "test_probe.py") == "ERROR"
    process.terminate.assert_called_once()
    assert len(cache_paths) == 1
    assert not cache_paths[0].exists()
