"""Independent annotations of two decisions in the repository's native hand.

At lines after SECOND DRAW, cypis28 discards one, bakter9 stands pat,
cypis28 bets and bakter9 calls all-in. The fixture profile below is synthetic
and does not establish PokerStars house rules.
"""

import hashlib
from decimal import Decimal
from pathlib import Path

from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.research_draw_advantage import DrawRuleProfile, run_draw_advantage_research

FIXTURE = Path(__file__).parent / "fixtures/hands/pokerstars/draw/triple_draw.txt"
SOURCE_SHA256 = "a98cba4f7595376c509d719705b436c6a0ee15ab324ab5fbb6a08b44d3c92634"


def test_native_triple_draw_persisted_decisions(importer, fresh_db, legacy_config):
    # Git may check out text fixtures with CRLF on Windows.
    canonical_bytes = FIXTURE.read_bytes().replace(b"\r\n", b"\n")
    assert hashlib.sha256(canonical_bytes).hexdigest() == SOURCE_SHA256
    importer.addImportFile(str(FIXTURE), "PokerStars")
    assert importer.runImport()[0] == 1
    profile = DrawRuleProfile(
        "wave9-synthetic-cap-v1", {0: Decimal("0.10"), 1: Decimal("0.10"), 2: Decimal("0.20"), 3: Decimal("0.20")}, 4
    )
    report = run_draw_advantage_research(
        fresh_db,
        {"game": ["27_3draw"]},
        load_hand=lambda key: hand_factory(key, legacy_config, fresh_db),
        rule_profile_for_hand=lambda _hand: profile,
    )
    rows = {(row["player_id"], row["action_no"], row["metric"]): row for row in report.decision_ledger}
    opening = rows[("cypis28", 23, "bet_draw_disadvantage")]
    assert (opening["draw_number"], opening["cards_drawn"], opening["opponent_id"], opening["opponent_count"]) == (
        2,
        1,
        "bakter9",
        0,
    )
    assert (opening["state"], opening["numerator"], opening["reason"]) == ("eligible", True, None)
    response = rows[("bakter9", 24, "raise_pat_vs_draw")]
    assert (response["draw_number"], response["cards_drawn"], response["opponent_id"], response["opponent_count"]) == (
        2,
        0,
        "cypis28",
        1,
    )
    # Bakter9 has only $0.18 left facing the $0.20 bet, so cannot raise.
    assert (response["state"], response["numerator"]) == ("unsupported", False)
    for row in (opening, response):
        assert row["site_hand_id"] == 35839001292
        assert row["decision_id"][0] == row["database_hand_id"]
