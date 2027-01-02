"""The synthetic benchmark checks complete report equivalence and counts."""

from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from tools.benchmark_research_situation_reuse import SYNTHETIC, compare


def test_synthetic_situation_benchmark(legacy_config):
    hand = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False).processHand(SYNTHETIC)
    result = compare({1: hand}, runs=1)
    assert result["current"]["decisions"] > 0
    assert result["current"]["report_sha256"] == result["previous"]["report_sha256"]
    assert result["previous"]["normalizations"] == 2 * result["current"]["normalizations"]
