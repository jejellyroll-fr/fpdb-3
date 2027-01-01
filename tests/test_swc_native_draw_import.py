"""Replay anonymized SwC draw evidence through the native decoder and Hand.py."""

from __future__ import annotations

import json
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from fpdb_3_legacy.http_capture_db_import import _native_public_import_copy
from fpdb_3_legacy.http_capture_hand_builder import HttpCaptureHandConfig, build_fpdb_hand
from fpdb_3_legacy.swc_native_capture import (
    NativeProtocolMessage,
    _native_draw_street,
    native_hand_is_publicly_importable,
    normalize_native_hands,
)
from tests.helpers.swc_native_payloads import (
    native_action_event,
    native_dealer_message,
    native_event_list,
    native_player_record,
    native_seat_block,
    native_state_payload,
    native_tournament_table,
)

FIXTURE = Path(__file__).parent / "fixtures" / "swc_native_draw_anonymized.json"


def _groups():
    return json.loads(FIXTURE.read_text())


def _name(player):
    return f"Player{player:02}"


def _messages(group):
    table, tournament = 10000001, 10000002
    payloads = [native_tournament_table(table, tournament, "Sample Mix")]
    for index, hand in enumerate(group["hands"]):
        label = f"Game changes to {hand['limit'].upper()} {group['label']} {'/'.join(hand['stakes'])}"
        payloads.append(b"\x1a\0" + bytes(4) + table.to_bytes(4, "little") + bytes(4) + label.encode() + b"\0")
        for state_index, (round_number, players, events) in enumerate(hand["states"]):
            seats = [None] * 6
            for seat, player, funds, cards in players:
                block = native_seat_block(funds=funds, cards=bytes([len(cards), *cards]))
                seats[seat] = block, native_player_record(player, _name(player))
            animations = native_event_list(*(native_action_event(*event) for event in events))
            payloads.append(
                native_state_payload(table, 20000000 + index, seats, round_number=round_number, events=animations)
            )
            if state_index == 0 and hand["started"]:
                payloads.append(native_dealer_message(table, "New hand started"))
        for ordinal, player, count in hand["draws"]:
            decision = f"draws {count}" if count else "stands pat"
            payloads.append(native_dealer_message(table, f"{ordinal.title()} draw: {_name(player)} {decision}"))
        for player, amount in hand["returns"]:
            payloads.append(native_dealer_message(table, f"Uncalled bet ({amount}) returned to {_name(player)}"))
        if hand["complete"]:
            payloads.append(native_dealer_message(table, "Hand complete"))
        for player, amount in hand["wins"]:
            payloads.append(native_dealer_message(table, f"{_name(player)} wins ({amount}): doesn't show cards"))
    start = datetime(2026, 11, 20, tzinfo=UTC)
    return [NativeProtocolMessage(start + timedelta(seconds=i), p, peer_port=20013) for i, p in enumerate(payloads)]


@pytest.mark.parametrize("group_index", range(5))
def test_observed_draw_hands_build_and_balance(group_index):
    group = _groups()[group_index]
    hands = normalize_native_hands(_messages(group), raw_ref="anonymized-fixture")
    imported = [hand for hand in hands if native_hand_is_publicly_importable(hand)]
    assert imported
    assert all(hand["game"]["category"] == group["category"] for hand in hands)
    if group_index == 0:
        assert len(imported) == 3
        assert all(hand["gametype"]["ante"] == 6 for hand in imported)
        assert not native_hand_is_publicly_importable(hands[0])
    else:
        assert len(imported) == 1
    for hand in imported:
        assert hand["native_seat_ledger"]["closed"]
        if group_index in (1, 2):
            assert (hand["gametype"]["sb"], hand["gametype"]["bb"]) == tuple(map(int, group["hands"][0]["stakes"]))
        candidate = _native_public_import_copy(hand)
        built = build_fpdb_hand(candidate, config=HttpCaptureHandConfig(site_ids={"SealsWithClubs": 23}))
        built.totalPot()
        built.assembleHand()
        assert built.totalpot == built.totalcollected
        assert sum(p["totalProfit"] for p in built.stats.handsplayers.values()) == 0
        for draw in hand["native_draws"]:
            action = "stands pat" if draw["cards_drawn"] == 0 else "discards"
            assert any(a["type"] == action and a["player"] == draw["player"] for a in hand["actions"])


@pytest.mark.parametrize("damage", ["draw", "unknown_action", "stack", "end", "baseline"])
def test_incomplete_draw_hands_stay_capture_only(damage):
    group = deepcopy(_groups()[0])
    target = group["hands"][2]
    if damage == "draw":
        target["draws"][0][2] = 9
    elif damage == "unknown_action":
        target["states"][1][2].append([25, 0, target["states"][1][1][0][0]])
    elif damage == "stack":
        target["states"][-1][1][0][2] += 1
    elif damage == "end":
        target["complete"] = False
    else:
        group["hands"] = [target]
    hands = normalize_native_hands(_messages(group), raw_ref="damaged-fixture")
    assert not native_hand_is_publicly_importable(hands[0 if damage == "baseline" else 2])


def test_missing_later_all_in_draw_decisions_are_not_importable():
    group = deepcopy(_groups()[2])
    hand = group["hands"][0]
    hand["draws"] = [draw for draw in hand["draws"] if draw[0] == "first"]
    for state in hand["states"]:
        if state[0] >= 4:
            state[2][:] = [event for event in state[2] if event[0] not in (18, 19)]
    assert not native_hand_is_publicly_importable(normalize_native_hands(_messages(group), raw_ref="damaged")[0])


@pytest.mark.parametrize(
    ("category", "round_number", "street"),
    [
        ("27_1draw", 2, "DEAL"),
        ("27_1draw", 3, "DRAWONE"),
        ("27_1draw", 4, "DRAWONE"),
        ("badugi", 4, "DRAWONE"),
        ("badugi", 5, "DRAWTWO"),
        ("badacey", 6, "DRAWTWO"),
        ("badeucey", 7, "DRAWTHREE"),
        ("27_3draw", 8, "DRAWTHREE"),
    ],
)
def test_betting_street_at_draw_transition(category, round_number, street):
    assert _native_draw_street(category, round_number) == street
