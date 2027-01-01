"""Certify legacy Betfair returning-player posts through a disposable database."""

from decimal import Decimal

import pytest

from fpdb_3_legacy.analytics_query import Query, run_query
from fpdb_3_legacy.BetfairToFpdb import Betfair
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.HandHistoryConverter import FpdbParseError
from fpdb_3_legacy.Importer import Importer
from tests.helpers.analytics_golden import build_config


def history(combined: bool) -> str:
    # Independently constructed hand. The return is an unmatched turn bet.
    posts = "Return posts big blind + dead [$0.30]\n" if combined else "Return posts small blind [$0.10]\n"
    action = "Return checks" if combined else "Return calls [$0.20]"
    return f"""***** Betfair Poker Hand History for Game 908172635 *****
NL $0.10/$0.20 Texas Hold'em - Monday, October 05, 12:00:00 GMT 2009
Table Sample 1 6-max (Real Money)
Seat 4 is the button
Total number of active players : 4
Seat 2: Return ( $20 )
Seat 4: Button ( $20 )
Seat 5: Small ( $20 )
Seat 6: Big ( $20 )
Small posts small blind [$0.10]
{posts}Big posts big blind [$0.20]
** Dealing down cards **
{action}
Button folds
Small calls [$0.10]
Big checks
** Dealing Flop ** [ 2c, 7d, Jh ]
Small checks
Big checks
Return bets [$3.80]
Small calls [$3.80]
Big folds
** Dealing Turn ** [ 4s ]
Small checks
Return bets [$0.40]
Small folds
Returning uncalled bet [$0.40] to Return
** Hand Conclusion **
Return wins $8.00 from main pot
************  Game 908172635 ends  ************
"""


def assert_native_debits(hand):
    # Source amounts after the unmatched turn wager is returned. The returning
    # seat owes 0.30 before the flop, of which 0.10 is dead money.
    assert dict(hand.pot.common) == {
        "Return": Decimal("0.10"),
        "Button": 0,
        "Small": 0,
        "Big": 0,
    }
    assert dict(hand.pot.committed) == {
        "Return": Decimal("4.00"),
        "Button": 0,
        "Small": Decimal("4.00"),
        "Big": Decimal("0.20"),
    }
    assert (hand.totalpot, hand.rake, hand.collectees) == (
        Decimal("8.30"),
        Decimal("0.30"),
        {"Return": Decimal("8.00")},
    )


POST_DECISION_FIELDS = (
    "street0VPI", "street0VPIChance", "street0OpenLimp", "street0OpenLimpChance",
    "raisedFirstIn", "raiseFirstInChance", "stealDone", "stealChance",
)


def expected_post_decisions(combined):
    # A combined poster has already matched the live price and checks.
    # A returning second small blind owes the full big blind and calls.
    if combined:
        return {
            "Return": (0, 1, 0, 0, 0, 1, 0, 1),
            "Button": (0, 1, 0, 1, 0, 1, 0, 1),
            "Small": (1, 1, 1, 1, 0, 1, 0, 1),
            "Big": (0, 1, 0, 0, 0, 0, 0, 0),
        }
    return {
        "Return": (1, 1, 1, 1, 0, 1, 0, 1),
        "Button": (0, 1, 0, 0, 0, 0, 0, 0),
        "Small": (1, 1, 0, 0, 0, 0, 0, 0),
        "Big": (0, 1, 0, 0, 0, 0, 0, 0),
    }


def assert_parsed_post_decisions(parsed, expected):
    parsed.stats.getStats(parsed)
    assert {
        name: tuple(int(bool(stats.get(field))) for field in POST_DECISION_FIELDS)
        for name, stats in parsed.stats.getHandsPlayers().items()
    } == expected


def assert_stored_post_decisions(db, hand_id, expected):
    stored = db.connection.execute(
        "SELECT p.name, hp.street0VPI, hp.street0VPIChance, hp.street0OpenLimp, hp.street0OpenLimpChance, "
        "hp.raisedFirstIn, hp.raiseFirstInChance, hp.stealDone, hp.stealChance "
        "FROM HandsPlayers hp JOIN Players p ON p.id=hp.playerId WHERE hp.handId=?", (hand_id,),
    ).fetchall()
    assert {name: tuple(int(bool(value)) for value in values) for name, *values in stored} == expected
    cached = db.connection.execute(
        "SELECT p.name, SUM(hc.street0VPI), SUM(hc.street0VPIChance), SUM(hc.street0OpenLimp), "
        "SUM(hc.street0OpenLimpChance), SUM(hc.raisedFirstIn), SUM(hc.raiseFirstInChance), "
        "SUM(hc.stealDone), SUM(hc.stealChance) "
        "FROM HudCache hc JOIN Players p ON p.id=hc.playerId GROUP BY p.name"
    ).fetchall()
    assert {name: tuple(int(value or 0) for value in values) for name, *values in cached} == expected


def parse_post_fixture(tmp_path, combined):
    source = history(combined)
    path = tmp_path / "hand.txt"
    path.write_text(source, encoding="utf-8")
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    parsed = Betfair(config=config, in_path="hand.txt", autostart=False).processHand(source)
    return path, config, parsed


@pytest.mark.parametrize("combined", [True, False], ids=["combined", "second-small"])
def test_returning_posts_survive_import_and_reload(tmp_path, combined):
    from fpdb_3_legacy.raise_eligibility import hand_decision_timeline

    path, config, parsed = parse_post_fixture(tmp_path, combined)
    assert_native_debits(parsed)
    returning_post = next(action for action in parsed.actions["BLINDSANTES"] if action[0] == "Return")
    expected_post = ("both", Decimal("0.30")) if combined else ("secondsb", Decimal("0.10"))
    assert returning_post[1:3] == expected_post
    expected_decisions = expected_post_decisions(combined)
    assert_parsed_post_decisions(parsed, expected_decisions)
    db = Database(config)
    db.recreate_tables()
    db.close_connection()

    for expected in ((1, 0), (0, 1)):
        importer = Importer(None, {"testData": False, "threads": 1}, config)
        try:
            importer.addImportFile(str(path), "Betfair")
            assert importer.runImport()[:2] == expected
        finally:
            importer.close()

    db = Database(config)
    try:
        [(hid,)] = db.connection.execute("SELECT id FROM Hands").fetchall()
        assert db.connection.execute(
            "SELECT SUM(pot), SUM(collected), SUM(rake) FROM HandsPots WHERE handId=?", (hid,)
        ).fetchone() == (830, 800, 30)
        expected_profit = {"Return": 390, "Button": 0, "Small": -400, "Big": -20}
        # The SQL committed column excludes separately recorded common money.
        expected_committed = {"Return": 400, "Button": 0, "Small": 400, "Big": 20}
        for rebuilt in (False, True):
            if rebuilt:
                db.rebuild_cache(None, None, "HudCache")
            assert_stored_post_decisions(db, hid, expected_decisions)
            rows = db.connection.execute(
                "SELECT p.name, hp.committed, hp.totalProfit FROM HandsPlayers hp "
                "JOIN Players p ON p.id=hp.playerId WHERE hp.handId=?",
                (hid,),
            ).fetchall()
            assert {name: committed for name, committed, _ in rows} == expected_committed
            assert {name: profit for name, _, profit in rows} == expected_profit
            restored = hand_factory(hid, config, db)
            assert restored is not None
            original_timeline = hand_decision_timeline(parsed)
            restored_timeline = hand_decision_timeline(restored)
            assert original_timeline.decisions is not None
            assert restored_timeline.decisions is not None, restored_timeline.unsupported_reason
            original = original_timeline.decisions[("PREFLOP", 0)]
            reloaded = restored_timeline.decisions[("PREFLOP", 0)]
            assert (reloaded.player, reloaded.to_call, reloaded.street_commitment, reloaded.can_raise) == (
                original.player, original.to_call, original.street_commitment, original.can_raise
            )
            restored.assembleHand()
            assert restored.totalpot == Decimal("8.30")
            assert restored.rake == Decimal("0.30")
            report = run_query(db, Query(metric="total_profit", group_by=("player",)))
            assert {row.group["player"]: row.value for row in report.rows} == expected_profit
            cached = dict(
                db.connection.execute(
                    "SELECT p.name, SUM(hc.totalProfit) FROM HudCache hc JOIN Players p ON p.id=hc.playerId GROUP BY p.name"
                ).fetchall()
            )
            assert cached == expected_profit
    finally:
        db.close_connection()


@pytest.mark.parametrize(
    ("combined", "bad_post"),
    [(True, "Return posts big blind + dead [$0.25]"), (False, "Return posts small blind [$0.05]")],
)
def test_unrecognized_post_is_rejected(tmp_path, combined, bad_post):
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    source = history(combined)
    original = "Return posts big blind + dead [$0.30]" if combined else "Return posts small blind [$0.10]"
    parser = Betfair(config=config, in_path="hand.txt", autostart=False)
    with pytest.raises(FpdbParseError):
        parser.processHand(source.replace(original, bad_post))


def test_native_debit_check_detects_displaced_cent(tmp_path):
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    hand = Betfair(config=config, in_path="hand.txt", autostart=False).processHand(history(True))
    assert_native_debits(hand)
    hand.pot.common["Return"] -= Decimal("0.01")
    hand.pot.common["Small"] += Decimal("0.01")
    with pytest.raises(AssertionError):
        assert_native_debits(hand)


@pytest.mark.parametrize("combined", [True, False], ids=["combined", "second-small"])
def test_returning_post_decisions_use_live_credit_only(tmp_path, combined):
    from fpdb_3_legacy.raise_eligibility import hand_decision_timeline

    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    hand = Betfair(config=config, in_path="hand.txt", autostart=False).processHand(history(combined))
    timeline = hand_decision_timeline(hand)
    assert timeline.unsupported_reason is None
    assert timeline.decisions is not None
    returning = timeline.decisions[("PREFLOP", 0)]
    assert returning.player == "Return"
    assert returning.live_price == Decimal("0.20")
    assert returning.street_commitment == (Decimal("0.20") if combined else Decimal("0"))
    assert returning.to_call == (Decimal("0") if combined else Decimal("0.20"))
    assert returning.can_call is (not combined)
    assert returning.can_raise is True
    assert returning.minimum_full_raise_to == Decimal("0.40")


@pytest.mark.parametrize("split", [None, (Decimal("0.20"), Decimal("0.09"))])
def test_combined_post_with_untrusted_split_remains_unsupported(tmp_path, split):
    from fpdb_3_legacy.raise_eligibility import hand_decision_timeline

    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    hand = Betfair(config=config, in_path="hand.txt", autostart=False).processHand(history(True))
    hand._forced_blind_splits = {} if split is None else {1: split}
    timeline = hand_decision_timeline(hand)
    assert timeline.decisions is None
    assert timeline.unsupported_reason == "unsupported_forced_post"
