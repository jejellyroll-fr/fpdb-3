"""Independent action ledgers for Draw check decisions (#1495).

The 5-card history is synthetic, not evidence of a native room rule.  The
explicit test profile below is a hypothetical capped game. Native fixtures are
kept separate from these rule-controlled examples.
"""

from decimal import Decimal as D
from pathlib import Path

import pytest

from fpdb_3_legacy import derived_stats_postflop
from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.DerivedStats import DerivedStats
from fpdb_3_legacy.fixed_limit_profiles import FixedLimitProfile, FixedLimitProfileRules
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from fpdb_3_legacy.WinamaxToFpdb import Winamax
from tests.helpers.declared_history import add_declared_fixture

DRAW = Path(__file__).parent / "fixtures/hands/pokerstars/draw"
SYNTHETIC = DRAW / "check_raise_after_pat_synthetic.txt"
NATIVE_CHECK_RAISE = (
    Path(__file__).resolve().parents[1]
    / "regression-test-files/cash/Stars/Draw/5-Carddraw-FL-USD-30-60-201605.check.raise.fix.txt"
)
NATIVE_TRIPLE_DRAW = (
    Path(__file__).resolve().parents[1]
    / "regression-test-files/cash/Winamax/Draw/Triple Draw 2-7-FL-6max-EUR-25-50-201611._8games_.txt"
)


def parse(path):
    hands = PokerStars(config=Config(), in_path=str(path), autostart=True).getProcessedHands()
    assert len(hands) == 1
    return hands[0]


def stats(hand):
    derived = DerivedStats()
    derived.handsplayers = {seat[1]: {} for seat in hand.players}
    derived.calcCheckCallRaise(hand)
    return derived.handsplayers


def synthetic_profile(cap=4):
    return FixedLimitProfile(
        room="synthetic",
        variant="fivedraw",
        structure="ring",
        version="test-only",
        bet_sizes_by_street=((0, D(1)), (1, D(2)), (2, D(2)), (3, D(4))),
        rules=FixedLimitProfileRules(
            max_full_bets=cap,
            heads_up_uncapped=False,
            all_in_full_bet_fraction=D("0.5"),
        ),
        provenance="Explicit hypothetical test rules, not a room policy",
    )


def install_profile(monkeypatch, cap=4):
    monkeypatch.setattr(derived_stats_postflop, "resolve_fixed_limit_profile", lambda hand: synthetic_profile(cap))


@pytest.mark.parametrize(
    ("response", "legacy", "legal"),
    [
        (("Checker", "calls", D(2), False), (True, True, False), (True, False)),
        (("Checker", "folds"), (True, False, False), (True, False)),
        (("Checker", "raises", D(2), D(4), D(2), False), (True, False, True), (True, True)),
    ],
)
def test_pat_check_opening_bet_response_ledger(monkeypatch, response, legacy, legal):
    hand = parse(SYNTHETIC)
    # Independent ordered ledger: pat is a draw, then check, opponent opens,
    # then the checker faces the first bet. Four bets are allowed in this
    # hypothetical profile, with a responder holding chips.
    hand.actions["DRAWONE"] = [
        ("Checker", "stands pat"),
        ("Hero", "discards", D(1)),
        ("Checker", "checks"),
        ("Hero", "bets", D(2), False),
        response,
    ]
    install_profile(monkeypatch)
    row = stats(hand)["Checker"]
    assert (
        tuple(row.get("street1" + key, False) for key in ("CheckCallRaiseChance", "CheckCallDone", "CheckRaiseDone"))
        == legacy
    )
    assert (row["street1CheckRaiseChanceV2"], row["street1CheckRaiseDoneV2"]) == legal


def test_cap_one_blocks_raise_even_when_call_is_observed(monkeypatch):
    hand = parse(SYNTHETIC)
    hand.actions["DRAWONE"] = [
        ("Checker", "stands pat"),
        ("Checker", "checks"),
        ("Hero", "bets", D(2), False),
        ("Checker", "calls", D(2), False),
    ]
    # A hypothetical one-bet cap, including the opening bet, leaves only
    # call/fold. Do not assign a legal raise opportunity.
    install_profile(monkeypatch, cap=1)
    row = stats(hand)["Checker"]
    assert row["street1CheckCallDone"] is True
    assert (row["street1CheckRaiseChanceV2"], row["street1CheckRaiseDoneV2"]) == (False, False)


def test_checked_through_and_intervening_raise_are_not_direct_opportunities(monkeypatch):
    hand = parse(SYNTHETIC)
    install_profile(monkeypatch)
    hand.actions["DRAWONE"] = [("Checker", "stands pat"), ("Checker", "checks"), ("Hero", "checks")]
    row = stats(hand)["Checker"]
    assert (row["street1CheckRaiseChanceV2"], row["street1CheckRaiseDoneV2"]) == (False, False)
    hand.players.append([3, "Third", "100.00", None, None])
    hand._source_seats += ((3, "Third", "100.00", False),)
    hand._verified_source_seats["Third"] = 3
    hand.actions["DRAWONE"] = [
        ("Checker", "checks"),
        ("Hero", "bets", D(2), False),
        ("Third", "raises", D(2), D(4), D(2), False),
        ("Checker", "calls", D(4), False),
    ]
    # The checker faces a raise over the opener, not the opening bet.
    row = stats(hand)["Checker"]
    assert (row["street1CheckRaiseChanceV2"], row["street1CheckRaiseDoneV2"]) == (False, False)


@pytest.mark.parametrize(
    "response",
    [
        ("Checker", "calls", D(2), False),
        ("Checker", "folds"),
        ("Checker", "raises", D(2), D(4), D(2), False),
    ],
)
def test_unverified_room_rights_are_unknown_for_every_outcome(response):
    hand = parse(SYNTHETIC)
    hand.actions["DRAWONE"] = [
        ("Checker", "stands pat"),
        ("Checker", "checks"),
        ("Hero", "bets", D(2), False),
        response,
    ]
    row = stats(hand)["Checker"]
    assert (row["street1CheckRaiseChanceV2"], row["street1CheckRaiseDoneV2"]) == (None, None)


def test_incomplete_trace_never_certifies_rights(monkeypatch):
    hand = parse(SYNTHETIC)
    install_profile(monkeypatch)
    hand.actions["DRAWONE"].insert(2, ("Hero", "unrecognized event"))
    row = stats(hand)["Checker"]
    assert (row["street1CheckRaiseChanceV2"], row["street1CheckRaiseDoneV2"]) == (None, None)


@pytest.mark.parametrize("bad_seat", [(3, "Missing"), (3, "Checker", "100", False)])
def test_incomplete_or_duplicate_seats_never_certify_rights(monkeypatch, bad_seat):
    hand = parse(SYNTHETIC)
    install_profile(monkeypatch)
    hand._source_seats = (*hand._source_seats, bad_seat)
    row = stats(hand)["Checker"]
    assert (row["street1CheckRaiseChanceV2"], row["street1CheckRaiseDoneV2"]) == (None, None)


@pytest.mark.parametrize("profile_known", [False, True])
def test_synthetic_draw_persisted_and_hud_rebuilt(importer, fresh_db, monkeypatch, profile_known):
    # This fixture is synthetic. No production profile is claimed for its room.
    if profile_known:
        install_profile(monkeypatch)
    add_declared_fixture(importer, SYNTHETIC, "PokerStars", "PokerStars.COM")
    stored, *_ = importer.runImport()
    assert stored == 1
    cursor = fresh_db.get_cursor()

    def ledger(table):
        cursor.execute(
            "SELECT P.name, T.street1CheckCallRaiseChance, T.street1CheckCallDone, "
            "T.street1CheckRaiseDone, T.street1CheckRaiseChanceV2, T.street1CheckRaiseDoneV2 "
            f"FROM {table} T JOIN Players P ON P.id = T.playerId ORDER BY P.name"
        )
        return cursor.fetchall()

    rights = (1, 1) if profile_known else (None, None)
    expected = [("Checker", 1, 0, 1, *rights), ("Hero", 0, 0, 0, 0, 0)]
    assert ledger("HandsPlayers") == expected
    assert ledger("HudCache") == expected
    fresh_db.rebuild_cache(None, None, "HudCache")
    assert ledger("HudCache") == expected


@pytest.mark.parametrize(
    ("filename", "player", "expected"),
    [
        ("5card_draw.txt", "Player2", ((True, True, False),)),
        ("badugi.txt", "Player4", ((True, True, False),) * 3),
        ("triple_draw.txt", "rumble1111", ((True, False, False), (False, False, False), (False, False, False))),
    ],
)
def test_native_draw_action_recounts(filename, player, expected):
    # Existing source histories, read in order: discard/pat precedes the
    # betting action. The triple-draw checker folds after an intervening raise.
    row = stats(parse(DRAW / filename))[player]
    for street, legacy in enumerate(expected, 1):
        assert (
            tuple(
                row.get(f"street{street}" + key, False)
                for key in ("CheckCallRaiseChance", "CheckCallDone", "CheckRaiseDone")
            )
            == legacy
        )
    if filename != "triple_draw.txt":
        for street in range(1, len(expected) + 1):
            # Neither five-card draw nor Badugi has a verified room profile.
            assert (row[f"street{street}CheckRaiseChanceV2"], row[f"street{street}CheckRaiseDoneV2"]) == (None, None)


def test_native_five_card_check_raise_keeps_first_response():
    hand = parse(NATIVE_CHECK_RAISE)
    assert str(hand.handid) == "153148513639"
    row = stats(hand)["Player0"]
    # Discard, check, opening bet, raise, re-raise, call. The later call
    # must not replace the first response. The room's cap remains unverified.
    assert tuple(
        row.get("street1" + key, False) for key in ("CheckCallRaiseChance", "CheckCallDone", "CheckRaiseDone")
    ) == (True, False, True)
    assert (row["street1CheckRaiseChanceV2"], row["street1CheckRaiseDoneV2"]) == (None, None)


def test_native_five_card_check_raise_persists_and_rebuilds(importer, fresh_db):
    add_declared_fixture(importer, NATIVE_CHECK_RAISE, "PokerStars", "PokerStars.COM")
    stored, *_ = importer.runImport()
    assert stored == 1
    cursor = fresh_db.get_cursor()

    def response(table):
        cursor.execute(
            "SELECT T.street1CheckCallRaiseChance, T.street1CheckCallDone, T.street1CheckRaiseDone, "
            "T.street1CheckRaiseChanceV2, T.street1CheckRaiseDoneV2 "
            f"FROM {table} T JOIN Players P ON P.id = T.playerId WHERE P.name = ?",
            ("Player0",),
        )
        return cursor.fetchone()

    expected = (1, 0, 1, None, None)
    assert response("HandsPlayers") == expected
    assert response("HudCache") == expected
    fresh_db.rebuild_cache(None, None, "HudCache")
    assert response("HudCache") == expected


def test_native_triple_draw_pat_responses_by_round():
    hands = Winamax(config=Config(), in_path=str(NATIVE_TRIPLE_DRAW), autostart=True).getProcessedHands()
    assert len(hands) == 1
    row = stats(hands[0])["Hero"]
    # PAT/check/call in the first two rounds, PAT/check/fold in the third.
    for street, called in ((1, True), (2, True), (3, False)):
        assert row[f"street{street}CheckCallRaiseChance"] is True
        assert row[f"street{street}CheckCallDone"] is called
        assert row[f"street{street}CheckRaiseDone"] is False
        assert row[f"street{street}CheckRaiseChanceV2"] is None
        assert row[f"street{street}CheckRaiseDoneV2"] is None


@pytest.mark.parametrize(
    ("relative_path", "player", "street", "legacy"),
    [
        ("holdem/check_raise_after_check.txt", "Hero", 1, (True, False, True)),
        ("holdem/5card_omaha.txt", "Player2", 1, (True, False, False)),
        ("stud/7stud.txt", "Player3", 3, (True, True, False)),
        ("stud/7stud.txt", "Player3", 4, (True, True, False)),
    ],
)
def test_non_draw_family_controls(relative_path, player, street, legacy):
    row = stats(parse(DRAW.parent / relative_path))[player]
    assert (
        tuple(
            row.get(f"street{street}" + key, False)
            for key in ("CheckCallRaiseChance", "CheckCallDone", "CheckRaiseDone")
        )
        == legacy
    )
    if relative_path == "holdem/check_raise_after_check.txt":
        assert (row["street1CheckRaiseChanceV2"], row["street1CheckRaiseDoneV2"]) == (True, True)


def test_all_in_opening_bet_has_no_responder(monkeypatch):
    hand = parse(SYNTHETIC)
    # Hero starts with 4: 2 committed before the draw, then the 2 bet is
    # all-in. No other opponent can respond to a raise.
    hand.players[0][2] = "4.00"
    if getattr(hand, "_source_seats", None):
        hand._source_seats = tuple(
            tuple(["4.00" if i == 2 and seat[1] == "Hero" else value for i, value in enumerate(seat)])
            for seat in hand._source_seats
        )
    hand.actions["DRAWONE"] = [
        ("Checker", "stands pat"),
        ("Checker", "checks"),
        ("Hero", "bets", D(2), True),
        ("Checker", "calls", D(2), False),
    ]
    install_profile(monkeypatch)
    row = stats(hand)["Checker"]
    assert row["street1CheckCallDone"] is True
    assert (row["street1CheckRaiseChanceV2"], row["street1CheckRaiseDoneV2"]) == (False, False)


@pytest.mark.parametrize(
    "response",
    [
        ("rumble1111", "calls", D("0.20"), False),
        ("rumble1111", "folds"),
        ("rumble1111", "raises", D("0.20"), D("0.40"), D("0.20"), False),
    ],
)
def test_partial_native_profile_does_not_infer_cap_from_response(response):
    hand = parse(DRAW / "triple_draw.txt")
    # Keep the native room, stakes and starting seats. This is a synthetic
    # continuation of the native prefix, not another native hand.
    actions = hand.actions["DRAWONE"]
    check = next(i for i, a in enumerate(actions) if a[0] == "rumble1111" and a[1] == "checks")
    bet = next(i for i in range(check + 1, len(actions)) if actions[i][1] == "bets")
    hand.actions["DRAWONE"] = actions[: bet + 1] + [response]
    row = stats(hand)["rumble1111"]
    assert (row["street1CheckRaiseChanceV2"], row["street1CheckRaiseDoneV2"]) == (None, None)


def test_three_draws_are_independent_decisions(monkeypatch):
    hand = parse(SYNTHETIC)
    hand.gametype["category"] = "27_3draw"
    hand.actionStreets.extend(["DRAWTWO", "DRAWTHREE"])
    hand.actions["DRAWONE"] = [
        ("Checker", "stands pat"),
        ("Checker", "checks"),
        ("Hero", "bets", D(2), False),
        ("Checker", "calls", D(2), False),
    ]
    hand.actions["DRAWTWO"] = [
        ("Checker", "discards", D(1)),
        ("Checker", "checks"),
        ("Hero", "bets", D(2), False),
        ("Checker", "raises", D(2), D(4), D(2), False),
        ("Hero", "calls", D(2), False),
    ]
    hand.actions["DRAWTHREE"] = [
        ("Checker", "stands pat"),
        ("Checker", "checks"),
        ("Hero", "bets", D(4), False),
        ("Checker", "folds"),
    ]
    install_profile(monkeypatch)
    row = stats(hand)["Checker"]
    # One direct opening bet faced on each round: call, raise, fold.
    assert [(row[f"street{i}CheckRaiseChanceV2"], row[f"street{i}CheckRaiseDoneV2"]) for i in (1, 2, 3)] == [
        (True, False),
        (True, True),
        (True, False),
    ]
    assert [row[f"street{i}CheckCallDone"] for i in (1, 2, 3)] == [True, False, False]
    assert [row[f"street{i}CheckRaiseDone"] for i in (1, 2, 3)] == [False, True, False]


def test_empty_street_and_first_action_bet_do_not_create_check_opportunities(monkeypatch):
    hand = parse(SYNTHETIC)
    install_profile(monkeypatch)
    hand.actions["DRAWONE"] = []
    row = stats(hand)["Checker"]
    assert (row["street1CheckRaiseChanceV2"], row["street1CheckRaiseDoneV2"]) == (False, False)
    hand.actions["DRAWONE"] = [
        ("Checker", "stands pat"),
        ("Checker", "bets", D(2), False),
        ("Hero", "calls", D(2), False),
    ]
    row = stats(hand)["Checker"]
    assert (row["street1CheckRaiseChanceV2"], row["street1CheckRaiseDoneV2"]) == (False, False)
