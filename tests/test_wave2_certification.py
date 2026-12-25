"""Independent controls for the Wave 2 migration and its historical defect."""

import ast
import subprocess
import sys
from pathlib import Path

import pytest

from fpdb_3_legacy import anonymize_hh
from fpdb_3_legacy.ImprovedErrorHandler import ScopedParseErrorHandler, get_improved_error_handler
from tests.test_wave2_seat_observation import TEXT

ROOT = Path(__file__).resolve().parents[1]


def test_no_production_addplayer_replacement():
    for name in ("anonymize_hh.py", "Hand.py", "HandHistoryConverter.py", "PartyPokerToFpdb.py"):
        tree = ast.parse((ROOT / "fpdb_3_legacy" / name).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                assert not any(isinstance(target, ast.Attribute) and target.attr == "addPlayer" for target in targets)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "setattr":
                assert not (len(node.args) > 1 and isinstance(node.args[1], ast.Constant)
                            and node.args[1].value == "addPlayer")


def test_historical_overlap_reproduced_in_isolated_process():
    # Reproduce the old save/install/restore sequence in a disposable interpreter.
    code = """
import threading
from types import SimpleNamespace
from fpdb_3_legacy.Hand import Hand
original = Hand.addPlayer
installed_a, installed_b, recorded, finished_a = (threading.Event() for _ in range(4))
seen = {"A": [], "B": []}
def install(actor):
    saved = Hand.addPlayer
    def record(hand, seat, name, *args, **kwargs):
        seen[actor].append(name)
        return saved(hand, seat, name, *args, **kwargs)
    Hand.addPlayer = record
    return saved
def a():
    saved = install("A")
    installed_a.set()
    assert installed_b.wait(5)
    assert recorded.wait(5)
    Hand.addPlayer = saved
    finished_a.set()
def b():
    assert installed_a.wait(5)
    saved = install("B")
    installed_b.set()
    hand = Hand.__new__(Hand)
    hand._seat_observer = None
    hand.players = []
    hand.stacks = {}
    hand.sitout = set()
    hand.actionStreets = []
    hand.pot = SimpleNamespace(addPlayer=lambda name: None)
    Hand.addPlayer(hand, 1, "foreign", "10")
    recorded.set()
    assert finished_a.wait(5)
    Hand.addPlayer = saved
threads = [threading.Thread(target=f) for f in (a, b)]
for thread in threads: thread.start()
for thread in threads: thread.join(6)
assert all(not thread.is_alive() for thread in threads)
assert seen == {"A": ["foreign"], "B": ["foreign"]}
assert Hand.addPlayer is not original
"""
    subprocess.run([sys.executable, "-c", code], cwd=ROOT, check=True, timeout=15)


def test_seat_reassignment_in_reparse_is_rejected(tmp_path, monkeypatch):
    source = tmp_path / "synthetic.txt"
    source.write_text(TEXT, encoding="utf-8")
    work = tmp_path / "work"
    work.mkdir()
    anon = anonymize_hh.Anonymizer("PokerStars", anonymize_hh.Mapping(), work)
    parsed = anon.collect(source, None)
    original_parse = anonymize_hh._parse

    def altered(*args, **kwargs):
        result = original_parse(*args, **kwargs)
        result.seat_evidence[0][0] = (99, result.seat_evidence[0][0][1])
        return result

    monkeypatch.setattr(anonymize_hh, "_parse", altered)
    with pytest.raises(ValueError, match="no longer parses"):
        anon.anonymize(source, work / "output.txt", parsed)


def test_private_handler_never_clears_live_history(monkeypatch):
    from fpdb_3_legacy import ImprovedErrorHandler as handlers

    live = handlers.ImprovedErrorHandler()
    live.record_error("synthetic-live", "error", "incomplete", "synthetic")
    monkeypatch.setattr(handlers, "_error_handler_instance", live)
    before = live.get_error_statistics("synthetic-live")
    private = ScopedParseErrorHandler()
    private.record_error("synthetic-live", "error", "timeout", "synthetic")
    private.cleanup_file_history("synthetic-live")
    assert get_improved_error_handler() is live
    assert live.get_error_statistics("synthetic-live") == before


def test_observation_order_controls_aliases(tmp_path):
    class Converter:
        def __init__(self, *, seat_observer, **kwargs):
            token = object()
            seat_observer(token, 2, "SyntheticZ", "10", None, False)
            seat_observer(token, 1, "SyntheticA", "10", None, False)
            self.numErrors = self.numPartial = 0

        def getProcessedHands(self):
            return []

    parsed = anonymize_hh._parse(Converter, None, tmp_path / "synthetic.txt")
    mapping = anonymize_hh.Mapping()
    for name in parsed.seated:
        mapping.add_name(name)
    assert mapping.names == {"SyntheticZ": "alice", "SyntheticA": "bob"}
