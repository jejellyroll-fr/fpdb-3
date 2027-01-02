"""Draw prefixes use one per-hand event index and match the full scan."""

from pathlib import Path

import pytest

from fpdb_3_legacy import player_situations as model
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from tests.helpers import analytics_golden as golden

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("fixture", ["draw/triple_draw.txt", "draw/5card_draw.txt"])
def test_indexed_draw_facts_match_full_scan(tmp_path, monkeypatch, fixture):
    config = golden.build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
    source = ROOT / "tests/fixtures/hands/pokerstars" / fixture
    hand, = PokerStars(config=config, in_path=str(source), autostart=True).getProcessedHands()
    hand.stats.getStats(hand)
    players = hand.stats.getHandsPlayers()
    actions = hand.stats.getHandsActions()
    rows = hand.stats.getNormalizedActionRows()
    facts = model._draw_context_facts
    word = model._word
    counts = []

    def run(indexed):
        inspected = []

        def count_word(row):
            inspected.append(1)
            return word(row)

        def compare(*args):
            # Count only the work inside the draw fact reader.
            with monkeypatch.context() as patch:
                patch.setattr(model, "_word", count_word)
                return facts(*args if indexed else args[:7])

        with monkeypatch.context() as patch:
            patch.setattr(model, "_draw_context_facts", compare)
            contexts = model.decision_contexts(hand, players, actions, normalized_rows=rows)
        counts.append(len(inspected))
        return contexts

    indexed = run(True)
    scanned = run(False)
    assert indexed == scanned and indexed
    assert any(context.draw_observations for context in indexed)
    assert counts[0] < counts[1]
