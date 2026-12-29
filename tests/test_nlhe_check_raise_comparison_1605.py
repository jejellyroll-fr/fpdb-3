"""Pin NLHE check-raise attribution on the native Stars parser fixture."""

from collections import Counter
from pathlib import Path

from fpdb_3_legacy.DerivedStats import DerivedStats
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from tests.test_raise_eligibility import _Config


def test_native_nlhe_check_raise_counts():
    root = Path(__file__).resolve().parents[1]
    fixture = root / "regression-test-files/cash/Stars/Flop/NLHE-6max-USD-0.05-0.10-200911.txt"
    parser = PokerStars(config=_Config())
    parser.obs = fixture.read_text()
    parser.index = 0
    parser.readFile = lambda: True
    counts = Counter()
    hands = []
    for raw in parser.allHandsAsList():
        hand = parser.processHand(raw)
        hands.append(str(hand.handid))
        stats = DerivedStats()
        stats.handsplayers = {player[1]: {} for player in hand.players}
        stats.calcCheckCallRaise(hand)
        for values in stats.handsplayers.values():
            for street in range(1, 4):
                counts[values[f"street{street}CheckRaiseChanceV2"], values[f"street{street}CheckRaiseDoneV2"]] += 1
    assert (len(hands), hands[0], hands[-1]) == (78, "35824118297", "35825214163")
    assert counts == {(False, False): 1204, (True, False): 45, (True, True): 2}
