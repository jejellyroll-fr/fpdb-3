"""Scoped seat observations preserve attempts before normal Hand filtering."""

from types import SimpleNamespace

import pytest

from fpdb_3_legacy.Exceptions import FpdbHandPartial
from fpdb_3_legacy.Hand import Hand
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from tests.helpers.parser_regression import hand_fingerprint


class Config:
    def get_import_parameters(self):
        return {
            "saveActions": True,
            "callFpdbHud": False,
            "cacheSessions": False,
            "publicDB": False,
            "importFilters": [],
            "handCount": 0,
            "fastFold": False,
        }

    def get_site_id(self, _site):
        return 32


TEXT = """PokerStars Hand #100001:  Hold'em No Limit ($0.05/$0.10 USD) - 2026/01/01 12:00:00 ET
Table 'Synthetic' 6-max Seat #1 is the button
Seat 1: SyntheticAlice ($10 in chips)
Seat 2: SyntheticBob ($10 in chips)
Seat 3: SyntheticIdle ($10 in chips) is sitting out
SyntheticBob: posts small blind $0.05
SyntheticAlice: posts big blind $0.10
*** HOLE CARDS ***
SyntheticBob: folds
Uncalled bet ($0.05) returned to SyntheticAlice
SyntheticAlice collected $0.10 from pot
*** SUMMARY ***
Total pot $0.10 | Rake $0
Seat 1: SyntheticAlice collected ($0.10)
Seat 2: SyntheticBob folded before Flop
Seat 3: SyntheticIdle is sitting out
"""


def test_observation_precedes_filter_and_rejection():
    events = []
    hand = Hand.__new__(Hand)
    import weakref

    class Owner:
        def __init__(self, observer):
            self.seat_observer = observer

    owner = Owner(lambda *event: events.append(event))
    hand._seat_observer_owner = weakref.ref(owner)
    hand.seat_observation_token = object()
    hand.players = []
    hand.stacks = {}
    hand.sitout = set()
    hand.actionStreets = []
    hand.pot = SimpleNamespace(addPlayer=lambda _name: None)
    hand.handid = "reused"
    hand.addPlayer(1, "SyntheticActive", "10")
    hand.addPlayer(2, "SyntheticIdle", "0", sitout=True)
    hand.addPlayer(3, "SyntheticMissing", None)
    with pytest.raises(FpdbHandPartial):
        hand.addPlayer(1, "SyntheticConflict", "1")
    hand.addPlayer(4, "SyntheticActive", "2")
    assert [event[1:4] for event in events] == [
        (1, "SyntheticActive", "10"),
        (2, "SyntheticIdle", "0"),
        (3, "SyntheticMissing", None),
        (1, "SyntheticConflict", "1"),
        (4, "SyntheticActive", "2"),
    ]
    assert all(event[0] is hand.seat_observation_token for event in events)
    assert [row[1] for row in hand.players] == ["SyntheticActive", "SyntheticIdle", "SyntheticActive"]
    assert hand.sitout == {"SyntheticIdle"}


def test_real_parser_scopes_tokens_and_preserves_output():
    events = []
    ordinary = PokerStars(Config(), autostart=False)
    observed = PokerStars(Config(), autostart=False, seat_observer=lambda *event: events.append(event))
    expected = ordinary.processHand(TEXT)
    first = observed.processHand(TEXT)
    second = observed.processHand(TEXT)
    assert hand_fingerprint(first) == hand_fingerprint(expected) == hand_fingerprint(second)
    assert first.seat_observation_token is not second.seat_observation_token
    first_events = [event for event in events if event[0] is first.seat_observation_token]
    second_events = [event for event in events if event[0] is second.seat_observation_token]
    assert [event[1:] for event in first_events] == [event[1:] for event in second_events]
    assert "SyntheticIdle" in [event[2] for event in first_events]
    assert "SyntheticIdle" not in [row[1] for row in first.players]
    assert expected.seat_observation_token is None






def test_synchronized_observations_do_not_change_live_import():
    import threading
    from concurrent.futures import ThreadPoolExecutor

    original = Hand.addPlayer
    barrier = threading.Barrier(3, timeout=8)
    release = threading.Event()
    streams = {"A": [], "B": []}
    control = PokerStars(Config(), autostart=False).processHand(TEXT)

    def parse(actor):
        def observe(*event):
            streams[actor].append(event)
            if len(streams[actor]) == 1:
                assert Hand.addPlayer is original
                barrier.wait()
                assert release.wait(8)

        parser = PokerStars(Config(), autostart=False, seat_observer=observe)
        return parser.processHand(TEXT.replace("Synthetic", actor + "Synthetic"))

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(parse, actor) for actor in ("A", "B")]
        try:
            barrier.wait()
            assert Hand.addPlayer is original
            live = PokerStars(Config(), autostart=False).processHand(TEXT)
            assert hand_fingerprint(live) == hand_fingerprint(control)
        finally:
            release.set()
        for future in futures:
            assert future.result(timeout=8).players
    assert Hand.addPlayer is original
    for actor, events in streams.items():
        assert [event[2] for event in events] == [
            actor + "SyntheticAlice",
            actor + "SyntheticBob",
            actor + "SyntheticIdle",
        ]


def test_registered_constructors_accept_scoped_options():
    import inspect

    from fpdb_3_legacy.parser_registry import PARSER_CLASS_REGISTRY

    for converter in PARSER_CLASS_REGISTRY.values():
        parameters = inspect.signature(converter).parameters
        accepts_kwargs = any(parameter.kind == inspect.Parameter.VAR_KEYWORD for parameter in parameters.values())
        assert accepts_kwargs or "seat_observer" in parameters


def _empty_hand(observer, text):
    hand = Hand.__new__(Hand)
    import weakref

    class Owner:
        def __init__(self, seat_observer):
            self.seat_observer = seat_observer

    owner = Owner(observer)
    hand._test_owner = owner
    hand._seat_observer_owner = weakref.ref(owner)
    hand.seat_observation_token = object()
    hand.handText = text
    hand.gametype = {"type": "ring"}
    hand.handid = "synthetic"
    hand.players = []
    hand.stacks = {}
    hand.sitout = set()
    hand.actionStreets = []
    hand.pot = SimpleNamespace(addPlayer=lambda _name: None)
    return hand


def test_fulltilt_observes_cash_seats_before_sitting_out_filter():
    from fpdb_3_legacy.FulltiltToFpdb import Fulltilt

    events = []
    text = """Seat 1: SyntheticAlpha ($10)
Seat 3: SyntheticIdle ($10)
Seat 2: SyntheticBeta ($10)
*** SUMMARY ***
Seat 3: SyntheticIdle is sitting out
"""
    hand = _empty_hand(lambda *event: events.append(event), text)
    Fulltilt.__new__(Fulltilt).readPlayerStacks(hand)
    assert [(event[1], event[2]) for event in events] == [
        (1, "SyntheticAlpha"),
        (3, "SyntheticIdle"),
        (2, "SyntheticBeta"),
    ]
    assert [player[1] for player in hand.players] == ["SyntheticAlpha", "SyntheticBeta"]
    assert events[1][-1] is True


def test_ipoker_reports_source_tournament_seats_before_remapping():
    from fpdb_3_legacy.iPoker.hand_info import IPokerHandInfoMixin

    events = []
    text = """<players>
    <player seat="3" name="SyntheticAlpha" chips="10" win="0" dealer="1"/>
    <player seat="7" name="SyntheticBeta" chips="10" win="0" dealer="0"/>
    </players>"""
    hand = _empty_hand(lambda *event: events.append(event), text)
    hand.rake = 0
    parser = IPokerHandInfoMixin.__new__(IPokerHandInfoMixin)
    parser.info = {"type": "tour"}
    parser.seat_mapping = {}
    parser.playerWinnings = {}
    plist, seats = parser._extract_player_info(hand)
    parser._remap_tournament_seats(plist, seats, hand)
    parser._add_players_to_hand(plist, hand)
    assert [(event[1], event[2]) for event in events] == [(3, "SyntheticAlpha"), (7, "SyntheticBeta")]
    assert [(player[0], player[1]) for player in hand.players] == [(1, "SyntheticAlpha"), (2, "SyntheticBeta")]


def test_reused_native_id_and_late_arrival_preserve_separate_evidence():
    events = []
    first = _empty_hand(lambda *event: events.append(event), "")
    second = _empty_hand(lambda *event: events.append(event), "")
    first.addPlayer(3, "SyntheticAlpha", "10", sitout=True)
    first.addPlayer(5, "SyntheticLate", "0")
    second.addPlayer(5, "SyntheticAlpha", "10")
    assert first.handid == second.handid
    assert events[0][0] is events[1][0] and events[2][0] is not events[0][0]
    assert [(event[1], event[2]) for event in events] == [
        (3, "SyntheticAlpha"),
        (5, "SyntheticLate"),
        (5, "SyntheticAlpha"),
    ]
    assert first.sitout == {"SyntheticAlpha"}
    assert [player[1] for player in first.players] == ["SyntheticAlpha", "SyntheticLate"]


def test_ipoker_reports_duplicate_source_seats_before_rejection():
    from fpdb_3_legacy.Exceptions import FpdbParseError
    from fpdb_3_legacy.iPoker.hand_info import IPokerHandInfoMixin

    events = []
    text = """<players>
    <player seat="3" name="SyntheticAlpha" chips="10"/>
    <player seat="3" name="SyntheticBeta" chips="10"/>
    </players>"""
    hand = _empty_hand(lambda *event: events.append(event), text)
    parser = IPokerHandInfoMixin.__new__(IPokerHandInfoMixin)
    with pytest.raises(FpdbParseError):
        parser._extract_player_info(hand)
    assert [(event[1], event[2]) for event in events] == [(3, "SyntheticAlpha"), (3, "SyntheticBeta")]


def test_action_only_names_do_not_claim_source_seats():
    events = []
    hand = _empty_hand(lambda *event: events.append(event), "")
    hand.addPlayer(1, "SyntheticActionOnly", "0", source_seat=None)
    assert events[0][1:3] == (None, "SyntheticActionOnly")
    assert hand.players[0][:2] == [1, "SyntheticActionOnly"]


def test_failed_parse_releases_its_observer():
    import gc
    import weakref

    class Observer:
        def __call__(self, *event):
            raise RuntimeError("synthetic failure")

    def fail():
        observer = Observer()
        reference = weakref.ref(observer)
        parser = PokerStars(Config(), autostart=False, seat_observer=observer)
        try:
            parser.processHand(TEXT)
        except RuntimeError:
            pass
        else:
            pytest.fail("expected the observer failure")
        return reference

    reference = fail()
    gc.collect()
    assert reference() is None
    assert PokerStars(Config(), autostart=False).processHand(TEXT).players

def test_completed_hand_does_not_retain_converter_or_private_collector():
    import gc
    import weakref

    class Collector:
        def __init__(self):
            self.events = []

        def __call__(self, *event):
            self.events.append(event)

    collector = Collector()
    collector_ref = weakref.ref(collector)
    parser = PokerStars(Config(), autostart=False, seat_observer=collector)
    parser_ref = weakref.ref(parser)
    hand = parser.processHand(TEXT)
    token = hand.seat_observation_token
    assert collector.events
    # Late observations remain associated with this hand while its converter
    # is live, even after another hand has completed.
    other = parser.processHand(TEXT)
    with pytest.raises(FpdbHandPartial):
        hand.addPlayer(hand.players[0][0], "SyntheticLate", "1")
    assert collector.events[-1][0] is token
    assert collector.events[-1][2] == "SyntheticLate"
    assert other.seat_observation_token is not token
    del parser, collector
    gc.collect()
    assert parser_ref() is None
    assert collector_ref() is None
    assert hand.seat_observation_token is token


@pytest.mark.parametrize("converter_name", ["base", "party"])
def test_seat_observer_preserves_positional_error_handler(converter_name):
    import inspect

    from fpdb_3_legacy.HandHistoryConverter import HandHistoryConverter
    from fpdb_3_legacy.PartyPokerToFpdb import PartyPoker

    converter = HandHistoryConverter if converter_name == "base" else PartyPoker
    signature = inspect.signature(converter.__init__)
    handler = object()
    bound = signature.bind(None, None, "-", "-", 0, False, False, False, "site", handler)
    assert bound.arguments["error_handler"] is handler
