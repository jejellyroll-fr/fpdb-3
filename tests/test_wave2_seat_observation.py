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
    hand._seat_observer = lambda *event: events.append(event)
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


def test_private_error_handler_is_installed_before_autostart():
    handler = object()

    class Probe(PokerStars):
        def parseHeader(self, *_args):
            raise NotImplementedError

        def start(self):
            assert self.error_handler is handler
            assert self.seat_observer is None

    Probe(Config(), error_handler=handler)


def test_private_parse_diagnostics_do_not_include_hand_text(caplog):
    import logging

    class PrivateHandler:
        redact_diagnostics = True

        def record_error(self, *_args):
            return object()

    parser = PokerStars(Config(), in_path="SYNTHETIC_PRIVATE_PATH", autostart=False, error_handler=PrivateHandler())
    parser.sanityCheck = lambda: True
    parser.allHandsAsList = lambda: ["SYNTHETIC_PRIVATE_TEXT"]
    parser.isSummary = lambda _text: False
    parser.isPartial = lambda _text: False
    parser.determineGameType = lambda _text: None
    captured = []
    parser.failed_hand_callback = lambda **kwargs: captured.append(kwargs)
    with caplog.at_level(logging.DEBUG):
        parser.start()
    assert parser.numErrors == 1
    assert parser.parsing_issues == ["[ERROR] Hand 1"]
    assert not captured
    assert "SYNTHETIC_PRIVATE" not in caplog.text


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
        assert accepts_kwargs or {"seat_observer", "error_handler"} <= parameters.keys()
