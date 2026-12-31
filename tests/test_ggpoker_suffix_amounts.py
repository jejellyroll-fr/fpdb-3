"""GG exports with currency symbols after stack and wager amounts."""

import re
from pathlib import Path

import pytest

from fpdb_3_legacy.GGPokerToFpdb import GGPoker
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.HandHistoryConverter import FpdbParseError


def test_suffix_amounts_preserve_hand_and_actions(legacy_config):
    fixture = Path(__file__).parent / "fixtures" / "hands" / "ggpoker" / "nlh_cash_6max.txt"
    source = fixture.read_text().split("\n\n")[0]
    suffixed = re.sub(r"\$(\d+(?:,\d{3})*(?:\.\d+)?)", r"\1 $", source)
    parser = GGPoker(
        legacy_config, in_path="synthetic.txt", autostart=False,
        source_declaration=SourceDeclaration("GGPoker", SourceKind.NATIVE),
    )
    expected = parser.processHand(source)
    actual = parser.processHand(suffixed)
    assert actual.actions == expected.actions
    assert actual.collectees == expected.collectees
    assert actual.totalpot == expected.totalpot
    assert actual.gametype == expected.gametype


def test_suffix_amounts_reject_conflicting_symbols():
    source = "Poker Hand #1: Hold'em No Limit ($1/$2) - date\nSeat 1: Alpha (10 $ in chips)\nSeat 2: Beta (10 ¥ in chips)"
    with pytest.raises(FpdbParseError, match="Conflicting GG currency"):
        GGPoker._normalize_money_suffixes(source)


def test_suffix_normalization_keeps_player_names():
    source = (
        "Poker Hand #1: Hold'em No Limit ($1/$2) - date\n"
        "Seat 1: Alpha 5 $ and Beta (10 $ in chips)\n"
        "Alpha 5 $ and Beta: calls 2 $\n"
        "Dealt to Alpha 5 $ and Beta [Ah Kd]\n"
        "Uncalled bet (2 $) returned to Alpha 5 $ and Beta"
    )
    normalized = GGPoker._normalize_money_suffixes(source)
    assert "Alpha 5 $ and Beta ($10 in chips)" in normalized
    assert "Alpha 5 $ and Beta: calls $2" in normalized
    assert "Dealt to Alpha 5 $ and Beta [Ah Kd]" in normalized
    assert "Uncalled bet ($2) returned to Alpha 5 $ and Beta" in normalized
