"""Real synthetic parsing concurrently with an ordinary import (#1645)."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from fpdb_3_legacy import anonymize_hh
from fpdb_3_legacy.Hand import Hand
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from tools.replayer_certification.hands import holdem_2max


class _Config:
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


@pytest.mark.parametrize("order", [(0, 1), (1, 0)])
def test_two_parses_and_normal_import_keep_seat_observations_scoped(tmp_path, order):
    original = Hand.addPlayer
    sources = []
    expected = []
    for label in ("One", "Two", "Normal"):
        names = {f"Synthetic{label}A", f"Synthetic{label}B"}
        text = holdem_2max().replace("alice", f"Synthetic{label}A").replace("bob", f"Synthetic{label}B")
        path = tmp_path / f"{label}.txt"
        path.write_text(text, encoding="utf-8")
        sources.append(path)
        expected.append(names)
    entered = [Event(), Event()]
    resume = [Event(), Event()]

    def converter(index):
        def parse(**kwargs):
            observer = kwargs["seat_observer"]

            def observe(*args):
                observer(*args)
                if not entered[index].is_set():
                    entered[index].set()
                    assert resume[index].wait(15)
                assert Hand.addPlayer is original

            kwargs["seat_observer"] = observe
            return PokerStars(**kwargs)

        return parse

    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = [pool.submit(anonymize_hh._parse, converter(i), _Config(), sources[i]) for i in range(2)]
        try:
            assert all(event.wait(15) for event in entered)
            assert Hand.addPlayer is original
            normal = pool.submit(PokerStars, config=_Config(), in_path=str(sources[2]), autostart=True).result(15)
            normal_hands = normal.getProcessedHands()
            assert len(normal_hands) == 1
            assert {player[1] for player in normal_hands[0].players} == expected[2]
            for i in order:
                resume[i].set()
                parsed = futures[i].result(15)
                assert set(parsed.seated) == expected[i]
                first, second = sorted(expected[i])
                assert parsed.seat_evidence == [[(1, first), (2, second)]]
                assert len(parsed.hands) == 1
                assert {player[1] for player in parsed.hands[0].players} == expected[i]
                assert Hand.addPlayer is original
        finally:
            for event in resume:
                event.set()
    assert Hand.addPlayer is original


def test_cli_api_and_debugger_use_collision_safe_aliases(tmp_path):
    import json
    import subprocess
    import sys

    source = tmp_path / "synthetic.txt"
    original = holdem_2max()
    source.write_text(original, encoding="utf-8")
    api_out, cli_out = tmp_path / "api", tmp_path / "cli"
    api_map, cli_map = tmp_path / "api.json", tmp_path / "cli.json"
    result = anonymize_hh.run("PokerStars", [source], api_out, api_map)
    assert len(result) == 1 and result[0].hands == 1
    subprocess.run(
        [
            "python",
            "-m",
            "fpdb_3_legacy.anonymize_hh",
            str(source),
            "--room",
            "PokerStars",
            "--out",
            str(cli_out),
            "--map",
            str(cli_map),
        ],
        executable=sys.executable,
        check=True,
        capture_output=True,
        text=True,
    )
    mapping = json.loads(api_map.read_text(encoding="utf-8"))
    assert mapping == json.loads(cli_map.read_text(encoding="utf-8"))
    aliases = mapping["names"]
    assert set(aliases) == {"alice", "bob"}
    assert len(set(aliases.values())) == 2
    assert not set(aliases) & set(aliases.values())
    api_text = (api_out / source.name).read_text(encoding="utf-8")
    assert api_text == (cli_out / source.name).read_text(encoding="utf-8")
    assert source.read_text(encoding="utf-8") == original
    before = PokerStars(config=_Config(), in_path=str(source), autostart=True).getProcessedHands()[0]
    after = PokerStars(config=_Config(), in_path=str(api_out / source.name), autostart=True).getProcessedHands()[0]
    assert [player[1] for player in after.players] == [aliases[player[1]] for player in before.players]
    expected_actions = {
        street: [(aliases.get(action[0], action[0]), *action[1:]) for action in actions]
        for street, actions in before.actions.items()
    }
    assert after.actions == expected_actions
    assert after.board == before.board
    debug_text, leftovers = anonymize_hh.anonymize_text(original, "PokerStars", ["alice", "bob"])
    assert leftovers == []
    assert "alice" not in debug_text and "bob" not in debug_text


def test_reserved_token_alias_never_matches_a_source():
    mapping = anonymize_hh.Mapping()
    mapping.reserve_tokens(["acct_0001", "acct_0002"])
    mapping.add_token("acct_0001", "acct_{:04d}")
    mapping.add_token("acct_0002", "acct_{:04d}")
    assert len(set(mapping.tokens.values())) == 2
    assert not set(mapping.tokens) & set(mapping.tokens.values())


@pytest.mark.parametrize("cancel", [False, True])
def test_failure_does_not_capture_late_seat_or_next_parse(tmp_path, cancel):
    from asyncio import CancelledError
    from types import SimpleNamespace

    original = Hand.addPlayer
    second_started, first_done = Event(), Event()

    def fail(*, seat_observer, **_kwargs):
        seat_observer(object(), 1, "FirstOnly", "10", None, False)
        assert second_started.wait(15)
        assert Hand.addPlayer is original
        if cancel:
            raise CancelledError
        raise RuntimeError("synthetic failure")

    def late(*, seat_observer, **_kwargs):
        token = object()
        seat_observer(token, 1, "SecondEarly", "10", None, False)
        second_started.set()
        assert first_done.wait(15)
        assert Hand.addPlayer is original
        seat_observer(token, 2, "SecondLate", None, None, True)
        return SimpleNamespace(numErrors=0, numPartial=0, getProcessedHands=lambda: [])

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(anonymize_hh._parse, fail, _Config(), tmp_path / "first")
        second = pool.submit(anonymize_hh._parse, late, _Config(), tmp_path / "second")
        try:
            with pytest.raises(CancelledError if cancel else ValueError):
                first.result(15)
        finally:
            first_done.set()
        parsed = second.result(15)
    assert parsed.seated == ["SecondEarly", "SecondLate"]
    assert parsed.seat_evidence == [[(1, "SecondEarly"), (2, "SecondLate")]]
    assert Hand.addPlayer is original

    def clean(*, seat_observer, **_kwargs):
        seat_observer(object(), 1, "Clean", "10", None, False)
        return SimpleNamespace(numErrors=0, numPartial=0, getProcessedHands=lambda: [])

    assert anonymize_hh._parse(clean, _Config(), tmp_path / "clean").seated == ["Clean"]
    assert Hand.addPlayer is original


@pytest.mark.parametrize("cancel", [False, True])
def test_real_parser_failure_does_not_affect_overlapping_parse(tmp_path, cancel):
    from asyncio import CancelledError

    original = Hand.addPlayer
    sources = []
    for label in ("First", "Second"):
        path = tmp_path / (label + ".txt")
        path.write_text(holdem_2max().replace("alice", label + "A").replace("bob", label + "B"),
                        encoding="utf-8")
        sources.append(path)
    second_entered, first_finished = Event(), Event()

    def failing(**kwargs):
        observe = kwargs["seat_observer"]

        def stop(*args):
            observe(*args)
            assert second_entered.wait(15)
            assert Hand.addPlayer is original
            if cancel:
                raise CancelledError
            raise RuntimeError("synthetic parser failure")

        kwargs["seat_observer"] = stop
        return PokerStars(**kwargs)

    def overlapping(**kwargs):
        observe = kwargs["seat_observer"]

        def pause(*args):
            observe(*args)
            if not second_entered.is_set():
                second_entered.set()
                assert first_finished.wait(15)
            assert Hand.addPlayer is original

        kwargs["seat_observer"] = pause
        return PokerStars(**kwargs)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(anonymize_hh._parse, failing, _Config(), sources[0])
        second = pool.submit(anonymize_hh._parse, overlapping, _Config(), sources[1])
        try:
            with pytest.raises(CancelledError if cancel else ValueError):
                first.result(15)
        finally:
            first_finished.set()
        parsed = second.result(15)
    assert parsed.seat_evidence == [[(1, "SecondA"), (2, "SecondB")]]
    assert {p[1] for p in parsed.hands[0].players} == {"SecondA", "SecondB"}
    assert Hand.addPlayer is original
    clean = anonymize_hh._parse(PokerStars, _Config(), sources[0])
    assert clean.seat_evidence == [[(1, "FirstA"), (2, "FirstB")]]
