"""Ordered-action oracle controls for RFI, steals, blind calls and stud raises.

The expectations below are derived from the textual action order, not from
production eligibility helpers. The original 78-hand corpus remains untouched.
"""

from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.derived_stats_preflop import _positive_preflop_call_decisions

GOLDEN = __import__("pathlib").Path(__file__).parent / "fixtures" / "analytics" / "golden"
RFI_QUERY = (
    "SELECT p.name, hp.raiseFirstInChance, hp.raisedFirstIn, hp.stealChance, hp.stealDone "
    "FROM HandsPlayers hp JOIN Players p ON p.id=hp.playerId"
)

# In 01_rfi_open, Frank and Anna fold before Boris opens from CO. All three
# acted while the pot was unopened; only Boris raised first-in and stole.
OPEN_EXPECTED = {"chance": {"Frank", "Anna", "Boris"}, "done": {"Boris"}, "steal_chance": {"Boris"}, "steal_done": {"Boris"}}
# In 04_open_3bet, Anna opens from EP and Boris 3-bets after the pot is open.
# This is a negative control: the later raise cannot become an RFI or steal.
THREEBET_EXPECTED = {"chance": {"Frank", "Anna"}, "done": {"Anna"}, "steal_chance": set(), "steal_done": set()}

@pytest.mark.parametrize(("fixture", "expected"), [("01_rfi_open.txt", OPEN_EXPECTED), ("04_open_3bet.txt", THREEBET_EXPECTED)])
def test_rfi_and_steal_follow_ordered_preflop_actions(importer, fresh_db, fixture, expected):
    importer.addBulkImportImportFileOrDir(str(GOLDEN / fixture))
    importer.runImport()
    cursor = fresh_db.get_cursor()
    cursor.execute(RFI_QUERY)
    rows = cursor.fetchall()
    assert len(rows) == 6
    actual = {
        key: {row[0] for row in rows if row[index]}
        for key, index in (("chance", 1), ("done", 2), ("steal_chance", 3), ("steal_done", 4))
    }
    assert actual == expected


@pytest.mark.parametrize("game", ["stud", "razz"])
def test_stud_and_razz_three_field_raise_advance_live_call_price(game):
    """Legacy stud raises are (player, action, increment), not cash tuples."""
    hand = SimpleNamespace(
        gametype={"bb": D("0.20"), "base": game},
        actions={"BLINDSANTES": [("bring-in", "bringin", D("0.10"))]},
    )
    actions = [
        ("Player2", "raises", D("0.25")),
        ("Player3", "calls", D("0.25")),
        ("Player1", "calls", D("0.15")),
    ]
    # Each player owes something at decision time; after the short-form raise
    # the price is .25, so the bring-in poster still has .15 to call.
    assert _positive_preflop_call_decisions(hand, actions) == [True, True, True]


@pytest.mark.parametrize(
    ("posts", "bb_action", "expected_limp_opportunity"),
    [
        (
            [("sb", "small blind", D("0.05")), ("bb", "big blind", D("0.10"))],
            ("bb", "checks", D(0)),
            False,
        ),
        (
            [
                ("sb", "small blind", D("0.05")),
                ("bb", "big blind", D("0.10")),
                ("straddler", "straddle", D("0.20")),
            ],
            ("bb", "calls", D("0.10")),
            True,
        ),
    ],
    ids=["ordinary-bb-option-is-not-positive-call", "live-straddle-gives-bb-positive-call"],
)
def test_bb_limp_opportunity_requires_positive_call(posts, bb_action, expected_limp_opportunity):
    hand = SimpleNamespace(gametype={"bb": D("0.10")}, actions={"BLINDSANTES": posts})
    (positive_call,) = _positive_preflop_call_decisions(hand, [bb_action])
    assert positive_call is expected_limp_opportunity
