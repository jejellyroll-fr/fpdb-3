"""Historical hook reproduction, run only in a disposable subprocess."""

import threading
from types import SimpleNamespace

from fpdb_3_legacy.Hand import Hand


def reproduce_historical_hook():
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
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(6)
    assert all(not thread.is_alive() for thread in threads)
    assert seen == {"A": ["foreign"], "B": ["foreign"]}
    assert Hand.addPlayer is not original
