"""Allowlisted export view for replay sharing (#1111, parent epic #1108).

Each test builds the public view of a real hand history, or of a synthetic
hand built for one privacy case, and checks what a forum reader would
receive: the view's data, the rendered labels, the serialized file, the
metadata and the suggested filename. Private sentinels planted on the hand
-- names, identifiers, table, time, notes, tags, HUD numbers, player
history, hidden cards -- must never reach any of them.
"""

from __future__ import annotations

import dataclasses
import json
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from fpdb_3_legacy.replay_share import (
    EXPORT_VIEW_VERSION,
    ExportOptions,
    ExportRefused,
    PublicHandView,
    build_export_view,
    export_metadata,
    export_view_to_json,
    render_export,
    suggested_filename,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "hands" / "pokerstars"
REGRESSION = Path(__file__).resolve().parents[1] / "regression-test-files"
CASH = "holdem/cash_nl_6max.txt"
STUD = "stud/7stud.txt"
TRIPLE_DRAW = "draw/triple_draw.txt"
FIVE_STUD = "cash/iPoker/Stud/5-StudL-USD-0.05-0.10-201111.Sample.with.showdown.xml"


def parse(config: Any, relative: str) -> Any:
    return PokerStars(config=config, in_path=str(FIXTURES / relative), autostart=True).getProcessedHands()[0]


def parse_ipoker(config: Any, relative: str) -> Any:
    from fpdb_3_legacy.iPokerToFpdb import iPoker

    return iPoker(config=config, in_path=str(REGRESSION / relative), autostart=True).getProcessedHands()[0]


def fake_hand(**overrides: Any) -> Any:
    """A minimal hold'em hand with the attributes the export view reads.

    Private attributes (site, table, hand id, time, history text) are
    deliberately absent: the view must not need them. Tests plant sentinels
    on them when they want to prove the view never reads them.
    """
    hand = SimpleNamespace(
        gametype={
            "limitType": "nl",
            "base": "hold",
            "category": "holdem",
            "type": "ring",
            "currency": "USD",
            "sb": "0.50",
            "bb": "1.00",
        },
        players=[[1, "Alice", "100.00"], [2, "Bob", "100.00"], [3, "Carol", "100.00"]],
        sitout=set(),
        hero="Alice",
        buttonpos=1,
        maxseats=3,
        handText="present",
        allStreets=["BLINDSANTES", "PREFLOP", "FLOP"],
        actionStreets=["BLINDSANTES", "PREFLOP", "FLOP"],
        holeStreets=["PREFLOP"],
        actions={
            "BLINDSANTES": [
                ("Bob", "small blind", Decimal("0.50"), False),
                ("Carol", "big blind", Decimal("1.00"), False),
            ],
            "PREFLOP": [
                ("Alice", "raises", Decimal("2.00"), Decimal("3.00"), Decimal("1.00"), False),
                ("Bob", "folds"),
                ("Carol", "calls", Decimal("2.00"), False),
            ],
            "FLOP": [
                ("Carol", "checks"),
                ("Alice", "bets", Decimal("2.00"), False),
                ("Carol", "folds"),
            ],
        },
        board={"BLINDSANTES": [], "PREFLOP": [], "FLOP": ["As", "Ks", "2d"]},
        holecards={"PREFLOP": {"Alice": [[], ["Ah", "Kh"]], "Bob": [[], ["2s", "2c"]]}},
        shown=set(),
        mucked=set(),
        folded={"Bob"},
        pot=SimpleNamespace(stp=Decimal("0"), returned={}),
        collected=[["Alice", "5.50"]],
        collectees={"Alice": Decimal("5.50")},
        totalpot=Decimal("5.50"),
        totalcollected=Decimal("5.50"),
        sym="$",
        sb=Decimal("0.50"),
        bb=Decimal("1.00"),
        runItTimes=0,
        cashOutAmounts={},
        splashWinnings={},
    )
    for key, value in overrides.items():
        setattr(hand, key, value)
    return hand


def all_strings(value: Any) -> list[str]:
    """Every string inside a view or a nested plain-data structure."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        found: list[str] = []
        for key, item in value.items():
            found += all_strings(key) + all_strings(item)
        return found
    if isinstance(value, (list, tuple, set, frozenset)):
        found = []
        for item in value:
            found += all_strings(item)
        return found
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        found = []
        for field in dataclasses.fields(value):
            found += all_strings(getattr(value, field.name))
        return found
    return []


def outputs_of(view: PublicHandView) -> list[str]:
    """Every surface a forum reader can receive: data, labels, file, metadata, filename."""
    return [
        *all_strings(view),
        render_export(view, format="text"),
        render_export(view, format="markdown"),
        render_export(view, format="bbcode"),
        export_view_to_json(view),
        *all_strings(export_metadata(view)),
        suggested_filename(view, "txt"),
    ]


def assert_never_leaked(hand: Any, sentinels: list[str], options: ExportOptions | None = None) -> None:
    view = build_export_view(hand, options)
    for surface in outputs_of(view):
        for sentinel in sentinels:
            assert sentinel not in surface, f"{sentinel!r} leaked into {surface!r}"


# -- the view of a real hand --------------------------------------------------


def test_the_cash_hand_exports_a_clean_readable_view(legacy_config) -> None:
    view = build_export_view(parse(legacy_config, CASH))

    assert view.version == EXPORT_VIEW_VERSION
    assert [seat.seat for seat in view.seats] == [1, 2, 3, 4, 5, 6]
    assert [seat.alias for seat in view.seats] == [
        "Hero",
        "Villain 1",
        "Villain 2",
        "Villain 3",
        "Villain 4",
        "Villain 5",
    ]
    assert render_export(view) == (
        "NL Hold'em 6-max - $0.50/$1.00\n"
        "\n"
        "Hero: BTN - $100.00\n"
        "Villain 1: SB - $100.00\n"
        "Villain 2: BB - $100.00\n"
        "Villain 3: LJ - $100.00\n"
        "Villain 4: HJ - $100.00\n"
        "Villain 5: CO - $100.00\n"
        "\n"
        "Blinds and antes\n"
        "Villain 1 posts SB $0.50\n"
        "Villain 2 posts BB $1.00\n"
        "\n"
        "Preflop - Pot $1.50\n"
        "Hero [Ah Kh]\n"
        "Villain 3, Villain 4 and Villain 5 fold\n"
        "Hero raises to $3.00\n"
        "Villain 1 calls $2.50\n"
        "Villain 2 folds\n"
        "\n"
        "Flop [As Ks 2d] - Pot $7.00\n"
        "Villain 1 checks\n"
        "Hero bets $4.00\n"
        "Villain 1 calls $4.00\n"
        "\n"
        "Turn [As Ks 2d] [Td] - Pot $15.00\n"
        "Villain 1 checks\n"
        "Hero bets $10.00\n"
        "Villain 1 raises to $20.00\n"
        "Hero calls $10.00\n"
        "\n"
        "River [As Ks 2d Td] [Qh] - Pot $55.00\n"
        "Villain 1 bets $20.00\n"
        "Hero calls $20.00\n"
        "\n"
        "Summary\n"
        "Villain 1 shows [2s 2c]\n"
        "Villain 1 wins $95.00\n"
        "Total pot $95.00\n"
    )


def test_no_name_or_identifier_leaks_by_default(legacy_config) -> None:
    hand = parse(legacy_config, CASH)
    assert_never_leaked(
        hand,
        [
            "Player1",
            "Player2",
            "Player3",
            "Player4",
            "Player5",
            "Player6",
            "PokerStars",
            "Test Table",
            "1234567890",
            "2023",
        ],
    )


def test_pot_ownership_follows_the_seats(legacy_config) -> None:
    view = build_export_view(parse(legacy_config, CASH))

    # Player2 sits on seat 2 and wins the pot: the winnings carry the stable
    # seat identifier, and the rendered label is that seat's alias.
    assert view.winnings == ((2, Decimal("95.00")),)
    assert view.total_pot == Decimal("95.00")
    assert view.seats[1].alias == "Villain 1"
    text = render_export(view)
    assert "Villain 1 wins $95.00" in text
    assert "Hero wins" not in text


def test_a_split_pot_keeps_each_winner_on_their_own_seat() -> None:
    hand = fake_hand(
        collectees={"Alice": Decimal("2.75"), "Carol": Decimal("2.75")},
        collected=[["Alice", "2.75"], ["Carol", "2.75"]],
        totalpot=Decimal("5.50"),
    )
    view = build_export_view(hand)

    assert view.winnings == ((1, Decimal("2.75")), (3, Decimal("2.75")))
    text = render_export(view)
    assert "Hero wins $2.75" in text
    assert "Villain 2 wins $2.75" in text


# -- stable seat identifiers and deterministic aliases ------------------------


def test_aliases_are_numbered_by_seat_order_not_action_order() -> None:
    # Button on seat 3: seat 4 acts first, but aliases follow the stable seat
    # order, so the same seat keeps the same alias however the hand plays.
    hand = fake_hand(
        players=[[1, "P1", "100.00"], [2, "P2", "100.00"], [3, "P3", "100.00"], [4, "P4", "100.00"]],
        hero="P2",
        buttonpos=3,
        maxseats=4,
        actions={
            "BLINDSANTES": [
                ("P4", "small blind", Decimal("0.50"), False),
                ("P1", "big blind", Decimal("1.00"), False),
            ],
            "PREFLOP": [
                ("P2", "raises", Decimal("2.00"), Decimal("3.00"), Decimal("1.00"), False),
                ("P4", "folds"),
                ("P3", "calls", Decimal("2.00"), False),
                ("P1", "folds"),
            ],
            "FLOP": [("P3", "bets", Decimal("2.00"), False), ("P2", "calls", Decimal("2.00"), False)],
        },
        holecards={"PREFLOP": {"P2": [[], ["Ah", "Kh"]], "P3": [[], ["2s", "2c"]]}},
        folded={"P1", "P4"},
        collectees={"P2": Decimal("7.00")},
        collected=[["P2", "7.00"]],
        totalpot=Decimal("7.00"),
    )
    view = build_export_view(hand)

    assert [(seat.seat, seat.alias) for seat in view.seats] == [
        (1, "Villain 1"),
        (2, "Hero"),
        (3, "Villain 2"),
        (4, "Villain 3"),
    ]
    assert {seat.seat: seat.position for seat in view.seats} == {1: "BB", 2: "CO", 3: "BTN", 4: "SB"}
    text = render_export(view)
    assert "Hero raises to $3.00" in text
    assert "Villain 2 calls $2.00" in text
    assert "Villain 3 folds" in text
    assert "Villain 1 folds" in text
    assert "2s" not in text  # seat 3's hidden cards stay hidden


def test_the_view_is_deterministic_and_option_independent() -> None:
    hand = fake_hand()
    first = build_export_view(hand)
    second = build_export_view(hand)
    assert first == second
    assert render_export(first) == render_export(second)
    # The privacy toggles change what is revealed, never who is who.
    assert [seat.alias for seat in build_export_view(hand, ExportOptions(hero_cards=False, results=False)).seats] == [
        seat.alias for seat in first.seats
    ]


# -- sentinel private values ---------------------------------------------------


def test_private_sentinels_never_reach_any_surface(legacy_config) -> None:
    hand = parse(legacy_config, CASH)
    hand.sitename = "SENTINEL-SITE-9f3a"
    hand.tablename = "SENTINEL-TABLE-7c21"
    hand.handid = "SENTINEL-ID-4457"
    hand.startTime = "SENTINEL-TIME-1999"
    hand.handText = "SENTINEL-HISTORY raw room text with Player1 and Player2"
    hand.in_path = "/private/SENTINEL-PATH-8b60/hand.txt"
    hand.tourNo = "SENTINEL-TOUR-2290"
    hand.tourneyName = "SENTINEL-TOURNAME-6613"
    hand.showdownStrings["Player2"] = "SENTINEL-SHOWDOWN-3385"
    hand.notes = "SENTINEL-NOTE-5527"
    hand.tags = ["SENTINEL-TAG-8849"]
    hand.player_history = {"Player2": "SENTINEL-PLAYER-HISTORY-1173"}
    hud = SimpleNamespace(
        stats={"VPIP": "SENTINEL-HUD-7391", "PFR": "SENTINEL-HUD-2268"},
        history="SENTINEL-HUD-HISTORY-9904",
    )
    hand.hud = hud
    hand.hud_stats = hud
    hand.stats.handsplayers["Player2"] = {"position": "SENTINEL-HUD-POSITION-5540"}

    assert_never_leaked(
        hand,
        [
            "Player1",
            "Player2",
            "Player3",
            "Player4",
            "Player5",
            "Player6",
            "SENTINEL-SITE-9f3a",
            "SENTINEL-TABLE-7c21",
            "SENTINEL-ID-4457",
            "SENTINEL-TIME-1999",
            "SENTINEL-HISTORY",
            "SENTINEL-PATH-8b60",
            "SENTINEL-TOUR-2290",
            "SENTINEL-TOURNAME-6613",
            "SENTINEL-SHOWDOWN-3385",
            "SENTINEL-NOTE-5527",
            "SENTINEL-TAG-8849",
            "SENTINEL-PLAYER-HISTORY-1173",
            "SENTINEL-HUD-7391",
            "SENTINEL-HUD-2268",
            "SENTINEL-HUD-HISTORY-9904",
            "SENTINEL-HUD-POSITION-5540",
        ],
    )


def test_a_populated_hud_leaks_nothing(legacy_config) -> None:
    """A fake populated HUD (never the real replay_hud modules) planted on the hand."""
    hand = parse(legacy_config, CASH)
    fake_hud = SimpleNamespace(
        profiles={"default": "SENTINEL-HUD-PROFILE-3312"},
        panels={"Player2": ["SENTINEL-HUD-PANEL-7745"]},
        stats={"Player2": {"VPIP": "SENTINEL-HUD-VPIP-6650", "Hands": "SENTINEL-HUD-HANDS-2281"}},
        history={"Player2": ["SENTINEL-HUD-HISTORY-9917"]},
        notes={"Player2": "SENTINEL-HUD-NOTE-4403"},
        tags={"Player2": ["SENTINEL-HUD-TAG-8836"]},
    )
    for attribute in ("hud", "hud_stats", "replay_hud", "dynamic_hud", "player_history"):
        setattr(hand, attribute, fake_hud)

    assert_never_leaked(
        hand,
        [
            "SENTINEL-HUD-PROFILE-3312",
            "SENTINEL-HUD-PANEL-7745",
            "SENTINEL-HUD-VPIP-6650",
            "SENTINEL-HUD-HANDS-2281",
            "SENTINEL-HUD-HISTORY-9917",
            "SENTINEL-HUD-NOTE-4403",
            "SENTINEL-HUD-TAG-8836",
            "Player1",
            "Player2",
        ],
    )


def test_lookalike_alias_names_cannot_collide() -> None:
    """Real players named like the aliases must not confuse the mapping.

    The internal keys are seats, so a player actually named "Hero" or
    "Villain 1" gets an alias of their own and their actions render under
    it -- never under the alias that only looks like their name.
    """
    hand = fake_hand(
        players=[[1, "Hero", "100.00"], [2, "Villain 1", "100.00"], [3, "VILLAIN 2", "100.00"]],
        hero="Villain 1",
        actions={
            "BLINDSANTES": [
                ("Villain 1", "small blind", Decimal("0.50"), False),
                ("VILLAIN 2", "big blind", Decimal("1.00"), False),
            ],
            "PREFLOP": [
                ("Hero", "raises", Decimal("2.00"), Decimal("3.00"), Decimal("1.00"), False),
                ("Villain 1", "calls", Decimal("2.50"), False),
                ("VILLAIN 2", "folds"),
            ],
            "FLOP": [("Hero", "bets", Decimal("2.00"), False), ("Villain 1", "folds")],
        },
        holecards={"PREFLOP": {"Villain 1": [[], ["Ah", "Kh"]], "Hero": [[], ["2s", "2c"]]}},
        folded={"VILLAIN 2"},
        collectees={"Hero": Decimal("5.50")},
        collected=[["Hero", "5.50"]],
    )
    view = build_export_view(hand)

    aliases = [seat.alias for seat in view.seats]
    assert len(set(aliases)) == len(aliases)
    assert aliases == ["Villain 1", "Hero", "Villain 2"]
    text = render_export(view)
    # The player named "Hero" (seat 1) is not the hand's hero: their actions
    # render under their own alias, and the real hero keeps "Hero".
    assert "Villain 1 raises to $3.00" in text
    assert "Hero calls $2.50" in text
    assert "Villain 1 wins $5.50" in text
    assert "VILLAIN 2" not in text
    for surface in outputs_of(view):
        assert "VILLAIN 2" not in surface


def test_non_ascii_names_are_dropped_everywhere() -> None:
    hand = fake_hand(
        players=[[1, "José", "100.00"], [2, "Zoë⚡", "100.00"], [3, "player≤3", "100.00"]],
        hero="José",
        actions={
            "BLINDSANTES": [
                ("Zoë⚡", "small blind", Decimal("0.50"), False),
                ("player≤3", "big blind", Decimal("1.00"), False),
            ],
            "PREFLOP": [
                ("José", "raises", Decimal("2.00"), Decimal("3.00"), Decimal("1.00"), False),
                ("Zoë⚡", "folds"),
                ("player≤3", "calls", Decimal("2.00"), False),
            ],
            "FLOP": [("player≤3", "checks"), ("José", "bets", Decimal("2.00"), False), ("player≤3", "folds")],
        },
        holecards={"PREFLOP": {"José": [[], ["Ah", "Kh"]]}},
        folded={"Zoë⚡"},
        collectees={"José": Decimal("5.50")},
        collected=[["José", "5.50"]],
    )
    view = build_export_view(hand)

    assert [seat.alias for seat in view.seats] == ["Hero", "Villain 1", "Villain 2"]
    assert_never_leaked(hand, ["José", "Zoë", "player≤3", "⚡", "≤"])
    assert suggested_filename(view, "txt") == "replay-nl-holdem-3max.txt"


# -- hidden cards --------------------------------------------------------------


def test_hidden_cards_stay_hidden() -> None:
    # Bob's cards are known to fpdb but Bob folded without showing them.
    hand = fake_hand()
    assert_never_leaked(hand, ["2s", "2c"])


def test_a_mucked_hand_is_not_a_public_reveal() -> None:
    hand = fake_hand(mucked={"Bob"}, folded=set())
    assert_never_leaked(hand, ["2s", "2c"])


def test_shown_cards_are_public_only_with_results() -> None:
    hand = fake_hand(shown={"Bob"}, folded=set())
    with_results = build_export_view(hand)
    assert any(reveal.cards == ("2s", "2c") for reveal in with_results.showdown)
    assert "Villain 1 shows [2s 2c]" in render_export(with_results)

    without_results = build_export_view(hand, ExportOptions(results=False))
    assert not without_results.showdown
    assert not without_results.winnings
    assert without_results.total_pot is None
    assert_never_leaked(hand, ["2s", "2c"], ExportOptions(results=False))


def test_the_hero_cards_follow_their_own_toggle() -> None:
    hand = fake_hand()
    assert "Hero [Ah Kh]" in render_export(build_export_view(hand))
    without = build_export_view(hand, ExportOptions(hero_cards=False))
    assert not any(reveal.kind == "hole" for street in without.streets for reveal in street.reveals)
    assert_never_leaked(hand, ["Ah", "Kh"], ExportOptions(hero_cards=False))


def test_unknown_card_markers_are_never_rendered() -> None:
    hand = fake_hand(holecards={"PREFLOP": {"Alice": [[], ["0x", "??"]], "Bob": [[], ["0x", "0x"]]}})
    view = build_export_view(hand)
    for surface in outputs_of(view):
        assert "0x" not in surface
        assert "??" not in surface


def test_seven_card_stud_withholds_the_face_down_seventh_street(legacy_config) -> None:
    hand = parse(legacy_config, STUD)
    view = build_export_view(hand)
    text = render_export(view)

    assert text.startswith("FL 7 Card Stud 8-max - $1.00/$2.00\n")
    assert "Villain 2 [5d]" in text  # an up card dealt on 4th street
    # The parser stores the 7th-street down card in the open slot for one
    # player: seventh street is dealt face down in seven-card stud, so it is
    # withheld rather than trusted.
    assert "Ts" not in text
    assert all("Ts" not in surface for surface in outputs_of(view))
    # Player1 tabled their hand: the showdown reveal is public with results.
    assert "Villain 1 shows [2h 2s 2d 4d Ad Ah As]" in text

    assert_never_leaked(hand, ["2h", "2s", "Ts"], ExportOptions(results=False))


def test_five_card_stud_keeps_its_public_fifth_street_card(legacy_config) -> None:
    """Regression: the face-down withholding must not reach five-card stud.

    Fifth street is dealt face up in five-card stud -- StudHand.addShownCards
    stores that final card in the open slot, and the canonical down slots
    (#1013) hide only the second-street hole card. With results off, the
    opponent's public up cards, fifth street included, must all be in the
    export; the hole card, which the iPoker parser files in the open slot
    beside the up card, must not be.
    """
    hand = parse_ipoker(legacy_config, FIVE_STUD)
    assert hand.gametype.get("category") == "5_studhi"
    assert hand.holecards["FIFTH"]["Player1"][0] == ["Kd"]  # the public fifth-street card
    assert "8h" in str(hand.holecards)  # the hole card, filed in the open slot

    view = build_export_view(hand, ExportOptions(results=False))
    text = render_export(view)
    assert "Villain 1 [Jd]" in text  # second street up card
    assert "Villain 1 [4c]" in text  # third street
    assert "Villain 1 [4s]" in text  # fourth street
    assert "Villain 1 [Kd]" in text  # fifth street: the regression
    assert_never_leaked(hand, ["8h"], ExportOptions(results=False))


def test_a_draw_showdown_fails_closed(legacy_config) -> None:
    hand = parse(legacy_config, TRIPLE_DRAW)
    with pytest.raises(ExportRefused) as refused:
        build_export_view(hand)
    assert refused.value.reasons

    view = build_export_view(hand, ExportOptions(results=False))
    # The hero's own cards are shareable; the tabled opponents' holdings are
    # not modeled, so they are refused rather than guessed.
    assert "Hero [8s Ts 8h 2s 3s]" in render_export(view)
    assert_never_leaked(
        hand, ["7c", "6d", "9c", "4s", "2c", "7s", "5s", "8d", "4h", "3c"], ExportOptions(results=False)
    )
    assert_never_leaked(
        hand, ["rumble1111", "cypis28", "bakter9", "TheLabman", "Eisenherz73"], ExportOptions(results=False)
    )


# -- fail-closed visibility rules ------------------------------------------------


def test_an_unsupported_game_base_is_refused() -> None:
    hand = fake_hand(gametype={**fake_hand().gametype, "base": "ofc"})
    with pytest.raises(ExportRefused) as refused:
        build_export_view(hand)
    assert any("base" in reason for reason in refused.value.reasons)


def test_a_hand_whose_card_visibility_cannot_be_established_is_refused() -> None:
    hand = fake_hand(holecards={"PREFLOP": {"Alice": "AhKh"}})
    with pytest.raises(ExportRefused):
        build_export_view(hand)


def test_unstable_seat_identifiers_are_refused() -> None:
    with pytest.raises(ExportRefused):
        build_export_view(fake_hand(players=[[1, "Alice", "100.00"], [1, "Bob", "100.00"]]))
    with pytest.raises(ExportRefused):
        build_export_view(fake_hand(players=[["one", "Alice", "100.00"], [2, "Bob", "100.00"]]))


def test_duplicate_player_names_are_refused() -> None:
    hand = fake_hand(players=[[1, "Alice", "100.00"], [2, "Alice", "100.00"], [3, "Carol", "100.00"]])
    with pytest.raises(ExportRefused):
        build_export_view(hand)


def test_multi_board_visibility_is_refused() -> None:
    hand = fake_hand(allStreets=["BLINDSANTES", "PREFLOP", "FLOP1", "FLOP2"])
    with pytest.raises(ExportRefused):
        build_export_view(hand)
    with pytest.raises(ExportRefused):
        build_export_view(fake_hand(runItTimes=2))


def test_an_unknown_action_word_is_refused() -> None:
    hand = fake_hand(actions={**fake_hand().actions, "FLOP": [("Carol", "splashes the pot", Decimal("2.00"), False)]})
    with pytest.raises(ExportRefused) as refused:
        build_export_view(hand)
    assert any("splashes the pot" in reason for reason in refused.value.reasons)


def test_an_action_by_an_unseated_player_is_refused() -> None:
    hand = fake_hand(actions={**fake_hand().actions, "FLOP": [("Mallory", "bets", Decimal("2.00"), False)]})
    with pytest.raises(ExportRefused):
        build_export_view(hand)


def test_cash_out_hands_are_refused() -> None:
    hand = fake_hand(cashOutAmounts={"Alice": Decimal("1.00")})
    with pytest.raises(ExportRefused):
        build_export_view(hand)


def test_a_refusal_carries_reasons_and_no_partial_view() -> None:
    hand = fake_hand(gametype={**fake_hand().gametype, "base": "ofc"})
    with pytest.raises(ExportRefused) as refused:
        build_export_view(hand)
    assert refused.value.reasons
    assert all(isinstance(reason, str) and reason for reason in refused.value.reasons)


# -- encoders never receive raw objects ----------------------------------------


def test_encoders_refuse_anything_but_the_view(legacy_config) -> None:
    hand = parse(legacy_config, CASH)
    with pytest.raises(TypeError):
        render_export(hand)
    with pytest.raises(TypeError):
        export_view_to_json(hand)
    with pytest.raises(TypeError):
        export_metadata(hand)
    with pytest.raises(TypeError):
        suggested_filename(hand, "txt")


def test_unknown_formats_and_extensions_are_refused(legacy_config) -> None:
    view = build_export_view(parse(legacy_config, CASH))
    with pytest.raises(ValueError):
        render_export(view, format="xml")
    with pytest.raises(ValueError):
        suggested_filename(view, "../evil")
    with pytest.raises(ValueError):
        suggested_filename(view, "t xt")


def test_options_are_validated() -> None:
    with pytest.raises(ValueError):
        ExportOptions(hero_cards="yes")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        ExportOptions(results=1)  # type: ignore[arg-type]


# -- the view is plain, immutable, allowlisted data ------------------------------


def test_the_view_is_frozen_plain_data(legacy_config) -> None:
    hand = parse(legacy_config, CASH)
    view = build_export_view(hand)

    with pytest.raises(dataclasses.FrozenInstanceError):
        view.title = "mutated"  # type: ignore[misc]

    def leaves(value: Any) -> list[Any]:
        if dataclasses.is_dataclass(value) and not isinstance(value, type):
            return [leaf for field in dataclasses.fields(value) for leaf in leaves(getattr(value, field.name))]
        if isinstance(value, tuple):
            return [leaf for item in value for leaf in leaves(item)]
        return [value]

    for leaf in leaves(view):
        assert leaf is None or isinstance(leaf, (str, int, bool, Decimal))
        assert leaf is not hand


def test_the_serialized_file_is_allowlisted(legacy_config) -> None:
    view = build_export_view(parse(legacy_config, CASH))
    payload = json.loads(export_view_to_json(view))

    assert set(payload) == {
        "version",
        "title",
        "game",
        "seats",
        "streets",
        "showdown",
        "returned",
        "winnings",
        "total_pot",
    }
    assert set(payload["game"]) == {"category", "limit", "table_size", "tournament", "chips", "symbol"}
    assert payload["version"] == EXPORT_VIEW_VERSION
    assert payload["winnings"] == [[2, "95.00"]]
    assert payload["total_pot"] == "95.00"
    assert [seat["alias"] for seat in payload["seats"]] == [
        "Hero",
        "Villain 1",
        "Villain 2",
        "Villain 3",
        "Villain 4",
        "Villain 5",
    ]
    raw = export_view_to_json(view)
    for sentinel in ("Player1", "Player2", "PokerStars", "Test Table", "1234567890", "2023"):
        assert sentinel not in raw


def test_metadata_and_suggested_filename_are_allowlisted(legacy_config) -> None:
    view = build_export_view(parse(legacy_config, CASH))

    metadata = export_metadata(view)
    assert set(metadata) == {"exporter", "export-view-version", "game", "limit", "table-size", "kind"}
    assert metadata["game"] == "holdem"
    assert metadata["limit"] == "nl"
    assert metadata["table-size"] == "6"
    assert metadata["kind"] == "ring"

    assert suggested_filename(view, "txt") == "replay-nl-holdem-6max.txt"
    assert suggested_filename(view, "md") == "replay-nl-holdem-6max.md"
    assert suggested_filename(view, ".md") == "replay-nl-holdem-6max.md"
    assert suggested_filename(view, "txt") == suggested_filename(build_export_view(parse(legacy_config, CASH)), "txt")


def test_a_tournament_filename_says_so_without_identifiers(legacy_config) -> None:
    hand = parse(legacy_config, CASH)
    hand.gametype = {**hand.gametype, "type": "tour"}
    hand.sym = ""
    view = build_export_view(hand)

    assert view.tournament is True
    assert view.chips is True
    assert suggested_filename(view, "txt") == "replay-nl-holdem-6max-tournament.txt"
    assert "tournament" in render_export(view).splitlines()[0]
    assert_never_leaked(hand, ["Player1", "Player2", "PokerStars", "Test Table", "1234567890"])


# -- nothing local is mutated ---------------------------------------------------


def test_building_and_rendering_mutates_nothing(legacy_config) -> None:
    hand = parse(legacy_config, CASH)

    class NoWriteConfig:
        """A preferences double that fails the test on any write."""

        def __setattr__(self, key: str, value: Any) -> None:
            raise AssertionError(f"preferences write attempted: {key}={value!r}")

    hand.config = NoWriteConfig()
    snapshot = {
        key: repr(getattr(hand, key))
        for key in (
            "gametype",
            "players",
            "actions",
            "board",
            "holecards",
            "shown",
            "mucked",
            "folded",
            "sitout",
            "collected",
            "collectees",
            "totalpot",
            "hero",
            "buttonpos",
            "maxseats",
        )
    }
    snapshot["pot.returned"] = repr(hand.pot.returned)

    view = build_export_view(hand)
    for surface in outputs_of(view):
        assert surface is not None

    for key, expected in snapshot.items():
        actual = repr(hand.pot.returned) if key == "pot.returned" else repr(getattr(hand, key))
        assert actual == expected, f"the hand changed under the export: {key}"


def test_markdown_and_bbcode_render_the_same_allowlisted_view(legacy_config) -> None:
    view = build_export_view(parse(legacy_config, CASH))

    markdown = render_export(view, format="markdown")
    assert markdown.startswith("**NL Hold'em 6-max - $0.50/$1.00**\n")
    assert "- Hero: BTN - $100.00" in markdown
    assert "**Summary**" in markdown

    bbcode = render_export(view, format="bbcode")
    assert bbcode.startswith("[b]NL Hold'em 6-max - $0.50/$1.00[/b]\n")
    assert "[b]Summary[/b]" in bbcode

    for surface in (markdown, bbcode):
        for sentinel in ("Player1", "Player2", "PokerStars", "Test Table", "1234567890", "2023"):
            assert sentinel not in surface
