"""Deterministic post-session review collections (#973, #980).

The money columns of a few hands are set to values just below, at and above each
threshold, so the assertions pin exact membership and reasons: a reversed
comparison, an inclusive bound turned exclusive, AND turned OR, or a missing
value counted as a match each changes one of them.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from fpdb_3_legacy import review_collections as rc
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.hand_bookmarks import HandBookmarkRepository
from fpdb_3_legacy.review_collections import RuleSelection, Scope, build_collection
from tests.bookmark_db import open_bookmark_db
from tests.test_hand_bookmarks import _count

BB = 100  # the stored big blind, in minor units

# One fixed statement per money column a test sets.
_SET_PLAYER_COLUMN = {
    "totalProfit": "UPDATE HandsPlayers SET totalProfit = ? WHERE handId = ? AND playerId = ?",
    "allInEV": "UPDATE HandsPlayers SET allInEV = ? WHERE handId = ? AND playerId = ?",
    "allInEVCalculated": "UPDATE HandsPlayers SET allInEVCalculated = ? WHERE handId = ? AND playerId = ?",
}


@pytest.fixture
def db(tmp_path: Path) -> Iterator[Database]:
    yield from open_bookmark_db(tmp_path)


def _rows(db, sql, params=()):
    cursor = db.get_cursor()
    cursor.execute(sql, params)
    return cursor.fetchall()


@pytest.fixture
def world(db):
    """Hero id and eight of their hands, with their money set by the test."""
    hero = _rows(db, "SELECT playerId, COUNT(*) c FROM HandsPlayers GROUP BY playerId ORDER BY c DESC, playerId")[0][0]
    hands = [
        int(r[0]) for r in _rows(db, "SELECT handId FROM HandsPlayers WHERE playerId = ? ORDER BY handId", (hero,))
    ]
    assert len(hands) >= 8
    cursor = db.get_cursor()
    cursor.execute("UPDATE Gametypes SET bigBlind = ?", (BB,))
    for hand in hands:  # a neutral baseline: nothing matches
        cursor.execute("UPDATE Hands SET finalPot = ? WHERE id = ?", (10 * BB, hand))
        cursor.execute(
            "UPDATE HandsPlayers SET totalProfit = 0, allInEV = NULL, allInEVCalculated = 0 "
            "WHERE handId = ? AND playerId = ?",
            (hand, hero),
        )
    db.commit()

    def set_hand(hand, *, pot=None, profit=None, ev=None, priced=None):
        if pot is not None:
            cursor.execute("UPDATE Hands SET finalPot = ? WHERE id = ?", (pot, hand))
        for column, value in (("totalProfit", profit), ("allInEV", ev), ("allInEVCalculated", priced)):
            if value is not None:
                cursor.execute(_SET_PLAYER_COLUMN[column], (value, hand, hero))
        db.commit()

    return hero, hands, set_hand


def _ids(db, hero, rule, threshold=None, **scope):
    result = build_collection(db, [RuleSelection(rule, threshold)], Scope((hero,), **scope))
    return list(result.hand_ids), result


def test_the_big_pot_threshold_is_inclusive(db, world) -> None:
    hero, hands, set_hand = world
    below, at, above = hands[:3]
    set_hand(below, pot=100 * BB - 1)
    set_hand(at, pot=100 * BB)
    set_hand(above, pot=100 * BB + 1)

    ids, result = _ids(db, hero, "big_pot_bb")

    assert ids == [at, above]
    assert result.reasons[at][0] == rc.Reason("big_pot_bb", 1, 100.0, 100, "big blinds")


def test_the_big_loss_counts_losses_only_and_is_inclusive(db, world) -> None:
    hero, hands, set_hand = world
    just_under, exactly, deeper, win = hands[:4]
    set_hand(just_under, profit=-50 * BB + 1)
    set_hand(exactly, profit=-50 * BB)
    set_hand(deeper, profit=-80 * BB)
    set_hand(win, profit=80 * BB)  # a big win is not a big loss

    ids, result = _ids(db, hero, "big_loss_bb")

    assert ids == [exactly, deeper]
    assert result.reasons[deeper][0].observed == -80.0


def test_the_ev_gap_needs_a_priced_ev_and_counts_either_direction(db, world) -> None:
    hero, hands, set_hand = world
    under, exact_up, exact_down, unpriced, no_ev = hands[:5]
    set_hand(under, profit=0, ev=20 * BB - 1, priced=1)
    set_hand(exact_up, profit=0, ev=20 * BB, priced=1)  # the EV is above the result
    set_hand(exact_down, profit=20 * BB, ev=0, priced=1)  # the result is above the EV
    set_hand(unpriced, profit=0, ev=500 * BB, priced=0)  # a huge gap, but the EV was never priced
    set_hand(no_ev, profit=0, ev=None, priced=1)

    ids, result = _ids(db, hero, "ev_gap_bb")

    assert ids == [exact_up, exact_down]
    # Missing is excluded and reported, not matched and not counted as zero.
    assert result.coverage.excluded["ev_gap_bb"] == {rc.EXCLUDED_EV_NOT_PRICED: 2 + len(hands) - 5}
    assert result.coverage.evaluated["ev_gap_bb"] == 3


def test_a_missing_or_zero_big_blind_excludes_instead_of_matching(db, world) -> None:
    hero, hands, set_hand = world
    set_hand(hands[0], pot=10_000 * BB, profit=-10_000 * BB)
    cursor = db.get_cursor()
    cursor.execute("UPDATE Gametypes SET bigBlind = 0")
    db.commit()

    for rule in ("big_pot_bb", "big_loss_bb", "ev_gap_bb"):
        ids, result = _ids(db, hero, rule)
        assert not ids
        assert result.coverage.excluded[rule] == {rc.EXCLUDED_NO_BLIND: len(hands)}
        assert result.coverage.evaluated.get(rule, 0) == 0


def test_overlapping_rules_deduplicate_and_keep_every_reason(db, world) -> None:
    hero, hands, set_hand = world
    both, pot_only, loss_only = hands[:3]
    set_hand(both, pot=200 * BB, profit=-60 * BB)
    set_hand(pot_only, pot=200 * BB)
    set_hand(loss_only, profit=-60 * BB)

    result = build_collection(db, [RuleSelection("big_pot_bb"), RuleSelection("big_loss_bb")], Scope((hero,)))

    assert list(result.hand_ids) == [both, pot_only, loss_only]
    assert [r.rule_id for r in result.reasons[both]] == ["big_pot_bb", "big_loss_bb"]
    assert [r.rule_id for r in result.reasons[pot_only]] == ["big_pot_bb"]
    assert [r.rule_id for r in result.reasons[loss_only]] == ["big_loss_bb"]


def test_the_same_data_and_rules_give_the_same_ids_every_time(db, world) -> None:
    hero, hands, set_hand = world
    for hand in hands[:5]:
        set_hand(hand, pot=150 * BB)
    first = build_collection(db, [RuleSelection("big_pot_bb", 120)], Scope((hero,)))
    second = build_collection(db, [RuleSelection("big_pot_bb", 120)], Scope((hero,)))
    assert first.hand_ids == second.hand_ids == tuple(sorted(hands[:5]))
    assert first.reasons == second.reasons
    assert rc.freeze(first) == rc.freeze(second)


def test_the_scope_narrows_and_cannot_be_widened_by_other_players(db, world) -> None:
    hero, hands, set_hand = world
    set_hand(hands[0], pot=500 * BB)
    assert not _ids(db, hero, "big_pot_bb", tournament=True)[0]  # a cash file has no tournament hands
    assert _ids(db, hero, "big_pot_bb", tournament=False)[0] == [hands[0]]
    assert not _ids(db, hero, "big_pot_bb", date_from="2999-01-01")[0]
    assert not _ids(db, hero, "big_pot_bb", date_to="1999-01-01")[0]
    assert _ids(db, hero, "big_pot_bb", date_from="1999-01-01", date_to="2999-01-01")[0] == [hands[0]]


def test_building_and_rebuilding_never_touch_annotations(db, world) -> None:
    hero, hands, set_hand = world
    set_hand(hands[0], pot=500 * BB)
    repo = HandBookmarkRepository(db)
    repo.mark(hands[0])
    repo.set_note(hands[0], "mine")
    repo.assign_tag(hands[0], "keep")
    repo.set_review_status(hands[0], "reviewed")
    assert _count(db, "HandBookmarks") == 1

    for _ in range(2):
        build_collection(db, [RuleSelection("big_pot_bb")], Scope((hero,)))

    bookmark = repo.get(hands[0])
    assert bookmark is not None and (bookmark.note, bookmark.tags, bookmark.review_status) == (
        "mine",
        ("keep",),
        "reviewed",
    )
    assert _count(db, "HandBookmarks") == 1


def test_a_cancelled_build_says_it_is_not_complete(db, world) -> None:
    hero, hands, set_hand = world
    set_hand(hands[0], pot=500 * BB)
    result = build_collection(db, [RuleSelection("big_pot_bb")], Scope((hero,)), should_cancel=lambda: True)
    assert not result.complete and not result.hand_ids


def test_promotion_bookmarks_only_chosen_candidates_and_keeps_existing_work(db, world) -> None:
    hero, hands, set_hand = world
    a, b, c = hands[:3]
    for hand in (a, b, c):
        set_hand(hand, pot=500 * BB)
    repo = HandBookmarkRepository(db)
    repo.mark(b)
    repo.set_note(b, "already mine")
    result = build_collection(db, [RuleSelection("big_pot_bb")], Scope((hero,)))

    report = rc.promote(repo, result, [a, b, hands[7]])  # hands[7] is not a candidate

    assert report.promoted == [a] and report.already_marked == [b]
    assert list(report.failed) == [hands[7]]
    assert repo.get(a).source == "rule"  # type: ignore[union-attr]
    assert repo.get(b).note == "already mine" and repo.get(b).source == "manual"  # type: ignore[union-attr]
    assert not repo.is_marked(c)  # a candidate nobody promoted stays a candidate


def test_a_snapshot_round_trips_and_dismissals_leave_the_collection_alone(db, world) -> None:
    hero, hands, set_hand = world
    set_hand(hands[0], pot=500 * BB)
    set_hand(hands[1], pot=500 * BB)
    result = build_collection(db, [RuleSelection("big_pot_bb")], Scope((hero,)))

    data = rc.thaw(rc.freeze(result, dismissed=[hands[1]]))

    assert [h["hand_id"] for h in data["hands"]] == [hands[0], hands[1]]
    assert data["dismissed"] == [hands[1]] and data["rules"] == [["big_pot_bb", 1, 100]]
    assert rc.candidates(result, data["dismissed"]) == (hands[0],)
    assert result.hand_ids == (hands[0], hands[1])
    for bad in ("not json", '{"schema": 99}', '{"schema": 1}'):
        with pytest.raises(ValueError):
            rc.thaw(bad)


def test_bad_selections_are_refused(db) -> None:
    with pytest.raises(ValueError, match="Unknown rule"):
        RuleSelection("is_a_mistake").resolved()
    for threshold in (0, -1, True, 1.5):
        with pytest.raises(ValueError, match="positive whole number"):
            RuleSelection("big_pot_bb", threshold).resolved()  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="hero's player ids"):
        Scope(())
    with pytest.raises(ValueError, match="at least one rule"):
        build_collection(db, [], Scope((1,)))
    with pytest.raises(ValueError, match="once"):
        build_collection(db, [RuleSelection("big_pot_bb"), RuleSelection("big_pot_bb", 5)], Scope((1,)))
