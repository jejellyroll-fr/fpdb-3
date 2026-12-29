"""Source-prefix pilots on pinned repository fixtures, using disposable SQLite.

Expected actions and prices were transcribed from the text before parsing.
These synthetic controls do not certify native room rules or historical repair.
"""

from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import Path

import pytest

from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.player_situations import decision_contexts
from tools.corpus.wave2_reconciliation import DecisionKey, Evidence, first_difference, reconcile

ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Pilot:
    path: str
    digest: str
    hand: str
    variant: str
    # actor, seat, street, global action, bettor, price in cents
    decisions: tuple[tuple[str, int, str, int, str | None, int], ...]


PILOTS = (
    Pilot("tests/fixtures/hands/pokerstars/holdem/cash_nl_6max.txt",
          "e7d0eda5cd161e8ff1618de3abb6fb4f10e78837836c1184133e0ad1dc80af70",
          "1234567890", "NLHE", (("Player1", 1, "river", 17, "Player2", 2000),)),
    Pilot("tests/fixtures/analytics/plo_river/01_plo4_river_two_barrels_bb_folds.txt",
          "f974bd1679cb2159eafd702b587c481d45b6f85283efb873f31e0e67eaa4bcf1",
          "3400000001", "PLO4", (("Erin", 5, "river", 15, None, 0), ("Erin", 5, "river", 17, "Cara", 1500))),
    Pilot("tests/fixtures/hands/pokerstars/stud/7stud.txt",
          "6ba673c9c619da5e8b4187f31c72204b1d9e561e9ed03c5a2c132ca76f38a92d",
          "3234567890", "STUD", (("Player1", 1, "flop", 8, "Player3", 100),)),
)

STREETS = ("preflop", "flop", "turn", "river", "seventh")
# Stored street indices use the shared vocabulary for these selected rounds.
# Stud fourth street is index 1, represented as "flop" by DecisionContext.
SOURCE_ACTIONS = {"NLHE": {17: "calls"}, "PLO4": {15: "checks", 17: "folds"}, "STUD": {8: "calls"}}


def key(pilot, seat, street, action):
    return DecisionKey("PokerStars", pilot.hand, pilot.variant, seat, street, action, "facing_price", "source-v1")


def expected_rows(pilot):
    return [Evidence(key(pilot, seat, street, action), {"bettor": bettor, "price": price})
            for _actor, seat, street, action, bettor, price in pilot.decisions]


def observed_rows(pilot, contexts):
    actors = {actor: seat for actor, seat, *_ in pilot.decisions}
    streets = {street for _, _, street, *_ in pilot.decisions}
    return [Evidence(key(pilot, actors[c.player_id], STREETS[c.street], c.action_no),
                     {"bettor": c.facing_player, "price": c.to_call})
            for c in contexts if c.player_id in actors and STREETS[c.street] in streets]


@pytest.mark.parametrize("pilot", PILOTS, ids=lambda p: p.variant)
def test_source_prefix_survives_import_and_reload(pilot, importer, fresh_db, legacy_config):
    source = ROOT / pilot.path
    assert sha256(source.read_bytes().replace(b"\r\n", b"\n")).hexdigest() == pilot.digest
    assert importer.addImportFile(str(source), "PokerStars")
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands WHERE siteHandNo=?", (pilot.hand,))
    (hand_id,) = cursor.fetchone()
    hand = hand_factory(hand_id, legacy_config, fresh_db)
    hand.assembleHand()
    contexts = decision_contexts(hand)
    actual = observed_rows(pilot, contexts)
    expected = expected_rows(pilot)
    # Check the two persisted action projections directly, before using the
    # reconstructed Hand. Only the labelled decisions are in this pilot.
    for table in ("HandsActions", "HandsSituations"):
        if table == "HandsActions":
            cursor.execute(
                "SELECT hp.seatNo,a.street,a.actionNo,a.actionType,a.facingActionType,a.facingAmount "
                "FROM HandsActions a JOIN HandsPlayers hp ON hp.handId=a.handId AND hp.playerId=a.playerId "
                "WHERE a.handId=? ORDER BY a.actionNo", (hand_id,),
            )
        else:
            cursor.execute(
                "SELECT hp.seatNo,a.street,a.actionNo,a.facingAction,a.facingAmount,a.toCall "
                "FROM HandsSituations a JOIN HandsPlayers hp ON hp.handId=a.handId AND hp.playerId=a.playerId "
                "WHERE a.handId=? ORDER BY a.actionNo", (hand_id,),
            )
        stored = {tuple(row[:3]): tuple(row[3:]) for row in cursor.fetchall()}
        for _actor, seat, street, action, bettor, price in pilot.decisions:
            identity = (seat, STREETS.index(street), action)
            assert identity in stored
            facts = stored[identity]
            facing_action = "bets" if bettor is not None else None
            if table == "HandsActions":
                assert facts == (SOURCE_ACTIONS[pilot.variant][action], facing_action, price)
            else:
                assert facts == (facing_action, price, price)
    assert reconcile(expected, actual, fields=("bettor", "price"), layer="reloaded") == []

    # An equal-size substitution must be caught before any aggregation.
    changed = [replace(actual[0], facts={**actual[0].facts, "price": actual[0].facts["price"] + 1}), *actual[1:]]
    difference = first_difference(expected, changed, fields=("bettor", "price"), layer="mutation")
    assert difference.field == "price" and difference.key == expected[0].key
    missing = first_difference(expected, actual[1:], fields=("bettor", "price"))
    assert missing.field == "decision"
    unknown = [replace(actual[0], facts={**actual[0].facts, "price": None}), *actual[1:]]
    assert first_difference(expected, unknown, fields=("price",)).field == "price"
