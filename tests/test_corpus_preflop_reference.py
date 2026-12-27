from tools.corpus.preflop_reference import compare, reference

SOURCE = """PokerStars Hand #synthetic
Seat 1: A ($10 in chips)
Seat 2: B ($10 in chips)
Seat 3: C ($10 in chips)
A: posts small blind $0.05
B: posts big blind $0.10
*** HOLE CARDS ***
C: folds
A: calls $0.05
B: checks
*** FLOP *** [2c 3c 4c]
"""
GAME = {"type": "ring", "category": "holdem", "limitType": "nl"}


def observed():
    return {
        "A": {
            "street0VPI": True,
            "street0Aggr": False,
            "raiseFirstInChance": 1,
            "raisedFirstIn": 0,
            "street0OpenLimpChance": 1,
            "street0OpenLimp": 1,
            "cnt_gp_limp": 1,
            "position": "SB",
        },
        "B": {
            "street0VPI": False,
            "street0Aggr": False,
            "raiseFirstInChance": 0,
            "raisedFirstIn": 0,
            "street0OpenLimpChance": 0,
            "street0OpenLimp": 0,
            "cnt_gp_limp": 0,
            "position": "BB",
        },
        "C": {
            "street0VPI": False,
            "street0Aggr": False,
            "raiseFirstInChance": 1,
            "raisedFirstIn": 0,
            "street0OpenLimpChance": 1,
            "street0OpenLimp": 0,
            "cnt_gp_limp": 0,
            "position": "BTN",
        },
    }


def test_source_reference_and_compensated_swap():
    assert reference(SOURCE)["status"] == "available"
    rows = observed()
    assert compare(SOURCE, GAME, rows)["status"] == "pass"
    rows["C"]["raiseFirstInChance"] = 0
    rows["B"]["raiseFirstInChance"] = 1
    findings = compare(SOURCE, GAME, rows)["findings"]
    assert {(f["seat"], f["metric"], f["reason"]) for f in findings} == {
        (2, "rfi", "counter_mismatch"),
        (3, "rfi", "counter_mismatch"),
    }


def test_duplicate_seat_is_unknown():
    source = SOURCE.replace("Seat 3: C", "Seat 2: C")
    assert reference(source)["reason"] == "duplicate_seat_or_name"


def test_extra_forced_post_is_unsupported():
    source = SOURCE.replace("*** HOLE CARDS ***", "C: posts ante $0.01\n*** HOLE CARDS ***")
    assert reference(source)["reason"] == "additional_forced_post"


def test_missing_actor_is_reported():
    rows = observed()
    del rows["A"]
    findings = compare(SOURCE, GAME, rows)["findings"]
    assert any(f["reason"] == "player_population_mismatch" for f in findings)


def test_realised_vpip_and_pfr_are_checked_per_player():
    rows = observed()
    rows["A"]["street0VPI"] = False
    rows["C"]["street0Aggr"] = True
    findings = compare(SOURCE, GAME, rows)["findings"]
    assert {(f["seat"], f["metric"], f["reason"]) for f in findings} == {
        (1, "vpip", "realised_action_mismatch"),
        (3, "pfr", "realised_action_mismatch"),
    }


def test_projection_exception_is_a_failure():
    from types import SimpleNamespace

    from tools.corpus.preflop_reference import check_hand

    def broken():
        raise KeyError("private detail")

    hand = SimpleNamespace(
        gametype={"type": "ring", "category": "holdem", "limitType": "nl"}, players=[], assembleHand=broken
    )
    assert check_hand(hand, "") == {"status": "fail", "reason": "projection_exception", "exception": "KeyError"}


def test_inactive_seat_is_not_a_decision_population_member():
    from tools.corpus.preflop_reference import reference

    source = "PokerStars Game #1\nSeat 1: A ($10 in chips)\nSeat 2: B ($10 in chips)\nSeat 3: C ($10 in chips)\nA: posts small blind $0.05\nB: posts big blind $0.10\nC: is sitting out\n*** HOLE CARDS ***\nA: folds\nB: checks\n*** FLOP ***"
    result = reference(source)
    assert result["status"] == "available"
    assert set(result["rows"]) == {"A", "B"}
