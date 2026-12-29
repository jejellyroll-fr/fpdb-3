"""Initial private deals own Hero attribution, including embedded draw lines."""

from types import SimpleNamespace

from fpdb_3_legacy.hh_batch import engine, identity
from fpdb_3_legacy.hh_batch.contracts import SourceFacts
from tests.test_hh1619_draw_research import SYNTHETIC_HAND


def parsed(tmp_path, text):
    source = tmp_path / "synthetic.txt"
    source.write_text(text, encoding="utf-8")
    with engine._silenced_logs():
        hands = engine._convert(SimpleNamespace(checkpoint=lambda: None), engine._config(tmp_path / "config"), "PokerStars", source)
    return hands[0]


def test_embedded_replacement_cannot_change_initial_hero(tmp_path):
    text = SYNTHETIC_HAND.replace(
        "Dealt to Player1 [Ah Kh Qh Jh Th]",
        "Dealt to Player1 [Ah Kh Qh Jh Th]\nDealt to Player2 [2c 3c 4c 5c] [6c]",
    )
    hand = parsed(tmp_path, text)
    assert hand.hero == "Player1"
    assert hand.dealt == {"Player1"}


def test_two_initial_private_deals_block_identity_resolution(tmp_path):
    text = SYNTHETIC_HAND.replace(
        "Dealt to Player1 [Ah Kh Qh Jh Th]",
        "Dealt to Player1 [Ah Kh Qh Jh Th]\nDealt to Player2 [2c 3c 4c 5c 6c]",
    )
    hand = parsed(tmp_path, text)
    assert hand.dealt == {"Player1", "Player2"}
    converted = engine._converted(hand)
    facts = SourceFacts(seats=(converted.seats,), names=tuple(name for _, name in converted.seats), hands=1)
    plan = identity.resolve_identities([facts], [[converted]])
    assert not plan.aliases
    assert "identity.ambiguous_hero" in {finding.code for finding in plan.findings}


def test_replacement_without_initial_deal_does_not_invent_hero(tmp_path):
    text = SYNTHETIC_HAND.replace("Dealt to Player1 [Ah Kh Qh Jh Th]", "Dealt to Player1 [Ah Kh Qh Jh] [Th]")
    hand = parsed(tmp_path, text)
    assert not hand.hero
    assert not hand.dealt
