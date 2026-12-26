"""Synthetic controls for business mutation regression tests."""

from fpdb_3_legacy.derived_stats_preflop import _record_preflop_flag
from tests.test_wave2_preflop import _history, _stats


def test_prior_opportunity_is_not_erased():
    flags = {}
    _record_preflop_flag(flags, "squeeze", True)
    _record_preflop_flag(flags, "squeeze", False)
    assert flags["squeeze"] is True


def test_small_positive_raise_remains_opportunity():
    player = _stats(_history("0.35", "folds")).handsplayers["Big"]
    assert player["street0_3BChance"] is True
    assert player["street0_SqueezeChance"] is True


def test_small_positive_raise_is_an_aggression_opportunity():
    player = _stats(_history("0.35", "folds")).handsplayers["Big"]
    assert player["street0AggrChance"] is True


def test_all_in_call_never_creates_unknown_raise_chance(monkeypatch):
    from fpdb_3_legacy import derived_stats_preflop

    monkeypatch.setattr(derived_stats_preflop, "_preflop_raise_is_open", lambda *args: None)
    player = _stats(_history("0.20", "calls")).handsplayers["Big"]
    assert player["street0_3BChance"] is False
    assert player["street0_SqueezeChance"] is False
