"""Same-interpreter Wave 2 isolation controls, using synthetic histories only."""

import asyncio
import logging
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from tests.test_wave2_seat_observation import TEXT, Config

from fpdb_3_legacy.anonymize_hh import Mapping, _parse
from fpdb_3_legacy.Hand import Hand
from fpdb_3_legacy.ImprovedErrorHandler import ScopedParseErrorHandler, get_improved_error_handler
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from tests.helpers.parser_regression import hand_fingerprint

TIMEOUT = 8


def _finish_overlapping_parses(futures, release, first, failure, cancel, original):
    release[first].set()
    if failure == first:
        with pytest.raises(asyncio.CancelledError if cancel else ValueError):
            futures[first].result(timeout=TIMEOUT)
    else:
        futures[first].result(timeout=TIMEOUT)
    assert Hand.addPlayer is original
    other = "B" if first == "A" else "A"
    release[other].set()
    if failure == other:
        with pytest.raises(asyncio.CancelledError if cancel else ValueError):
            futures[other].result(timeout=TIMEOUT)
    else:
        futures[other].result(timeout=TIMEOUT)


def _gated_converter(actor, *, handlers, streams, references, barrier, release, failure, cancel, late, first):
    class GatedPokerStars(PokerStars):
        def __init__(self, **kwargs):
            observer = kwargs["seat_observer"]
            handlers[actor] = kwargs["error_handler"]
            entered = False

            def observe(*event):
                nonlocal entered
                references.append(Hand.addPlayer)
                observer(*event)
                streams[actor].append(event[2])
                if not entered:
                    entered = True
                    barrier.wait()
                    if not release[actor].wait(TIMEOUT):
                        raise TimeoutError("release timeout")
                    if failure == actor:
                        if cancel:
                            raise asyncio.CancelledError
                        raise RuntimeError("SYNTH_PRIVATE_FAILURE")

            kwargs["seat_observer"] = observe
            super().__init__(**kwargs)

        def processHand(self, text):
            hand = super().processHand(text)
            if late and actor != first:
                hand.addPlayer(5, f"{actor}Late", "10")
            return hand

    return GatedPokerStars

def _overlap(tmp_path, *, first, failure=None, late=False, same_path=False, cancel=False):
    """Hold both parsers inside their first observation while a live parse runs."""
    original = Hand.addPlayer
    barrier = threading.Barrier(3, timeout=TIMEOUT)
    release = {actor: threading.Event() for actor in ("A", "B")}
    streams = {actor: [] for actor in ("A", "B")}
    references = []
    handlers = {}
    paths = {}
    for actor in ("A", "B"):
        path = tmp_path / ("shared.txt" if same_path else f"{actor}.txt")
        prefix = "Shared" if same_path else actor
        path.write_text(TEXT.replace("Synthetic", f"{prefix}Synthetic"), encoding="utf-8")
        paths[actor] = path


    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = {actor: pool.submit(_parse, _gated_converter(actor, handlers=handlers, streams=streams, references=references, barrier=barrier, release=release,
                                           failure=failure, cancel=cancel, late=late, first=first), Config(), paths[actor]) for actor in ("A", "B")}
        try:
            barrier.wait()
            assert Hand.addPlayer is original
            live = PokerStars(Config(), autostart=False).processHand(TEXT)
            control = PokerStars(Config(), autostart=False).processHand(TEXT)
            assert hand_fingerprint(live) == hand_fingerprint(control)
            _finish_overlapping_parses(futures, release, first, failure, cancel, original)
        finally:
            for event in release.values():
                event.set()
    assert Hand.addPlayer is original
    assert references and all(reference is original for reference in references)
    assert handlers["A"] is not handlers["B"]
    for actor, stream in streams.items():
        expected = "Shared" if same_path else actor
        assert stream and all(name.startswith(expected + "Synthetic") or name == f"{actor}Late" for name in stream)
    assert Hand.addPlayer is original
    return streams


@pytest.mark.parametrize("first", ["A", "B"], ids=["C02-A-first", "C03-B-first"])
def test_finish_orders(tmp_path, first):
    _overlap(tmp_path, first=first)


@pytest.mark.parametrize("failure", ["A", "B"], ids=["C04-A-fails", "C05-B-fails"])
def test_failure_does_not_affect_other_parse(tmp_path, failure):
    _overlap(tmp_path, first=failure, failure=failure)
    assert PokerStars(Config(), autostart=False).processHand(TEXT).players


def test_c01_live_import_and_c07_late_seat(tmp_path):
    streams = _overlap(tmp_path, first="A", late=True)
    assert streams["B"][-1] == "BLate"


def test_c06_cancel_then_continue(tmp_path):
    _overlap(tmp_path, first="A", failure="A", late=True, cancel=True)


def test_c11_same_source_path(tmp_path):
    _overlap(tmp_path, first="B", same_path=True)


def test_c08_reentrant_parse_has_own_scope(tmp_path):
    original = Hand.addPlayer
    outer = tmp_path / "outer.txt"
    inner = tmp_path / "inner.txt"
    outer.write_text(TEXT, encoding="utf-8")
    inner.write_text(TEXT.replace("Synthetic", "Inner"), encoding="utf-8")
    nested = []

    class Reentrant(PokerStars):
        def __init__(self, **kwargs):
            observer = kwargs["seat_observer"]

            def observe(*event):
                if not nested:
                    nested.append(_parse(PokerStars, Config(), inner).seated)
                observer(*event)

            kwargs["seat_observer"] = observe
            super().__init__(**kwargs)

    parsed = _parse(Reentrant, Config(), outer)
    assert nested == [["InnerAlice", "InnerBob", "InnerIdle"]]
    assert parsed.seated == ["SyntheticAlice", "SyntheticBob", "SyntheticIdle"]
    assert Hand.addPlayer is original


def test_c09_clean_import_after_failed_scopes(tmp_path):
    _overlap(tmp_path, first="B", failure="B")
    live = get_improved_error_handler()
    before = dict(live.error_history)
    private = ScopedParseErrorHandler()
    private.record_error("same", "error", "timeout", "private")
    assert live.error_history == before
    assert PokerStars(Config(), autostart=False).processHand(TEXT).players


def test_c10_identical_names_have_independent_mappings():
    first, second = Mapping(), Mapping()
    first.add_name("SyntheticOne", hero=True)
    second.add_name("SyntheticOne")
    assert first.names == {"SyntheticOne": "Hero"}
    assert second.names == {"SyntheticOne": "alice"}


def test_c12_collision_is_local(tmp_path):
    path = tmp_path / "synthetic.txt"
    path.write_text(TEXT, encoding="utf-8")
    original = Hand.addPlayer

    class Collision(PokerStars):
        def __init__(self, **kwargs):
            observer = kwargs["seat_observer"]

            def observe(token, seat, name, chips, position, sitout):
                observer(token, seat, name, chips, position, sitout)
                if seat == 1:
                    observer(token, seat, "OtherSynthetic", chips, position, sitout)

            kwargs["seat_observer"] = observe
            super().__init__(**kwargs)

    with pytest.raises(ValueError, match="conflicting seat identities"):
        _parse(Collision, Config(), path)
    assert _parse(PokerStars, Config(), path).seated == ["SyntheticAlice", "SyntheticBob", "SyntheticIdle"]
    assert Hand.addPlayer is original


def test_private_real_parser_logs_no_synthetic_markers(tmp_path, caplog):
    path = tmp_path / "SYNTH_PRIVATE_PATH.txt"
    path.write_text(TEXT.replace("Synthetic", "SYNTH_PRIVATE_NAME"), encoding="utf-8")
    with caplog.at_level(logging.DEBUG):
        parsed = _parse(PokerStars, Config(), path)
    assert parsed.seated
    assert "SYNTH_PRIVATE" not in caplog.text
