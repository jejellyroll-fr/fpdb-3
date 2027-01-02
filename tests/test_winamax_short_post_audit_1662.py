"""Synthetic short and absent blind controls for the read-only Winamax audit."""

from pathlib import Path

import pytest

from tools.audit_winamax_blinds_1662 import expected_posts, reconcile_cache, replay_matches, run_worker


def _history(short):
    header = """Winamax Poker - CashGame - HandId: #991000001662-12-1 - Holdem no limit (0.20€/0.40€) - 2026/01/01 12:00:00 UTC
Table: 'Synthetic' 3-max (real money)
Seat 1: Aster (0.15€)
Seat 2: Beryl (10€)
Seat 3: Cyra (10€)
*** ANTE/BLINDS ***
"""
    if short:
        return (
            header
            + """Aster posts small blind 0.15€ and is all-in
Beryl posts big blind 0.40€
*** PRE-FLOP ***
Dealt to Beryl [As Kc]
Cyra folds
*** FLOP *** [2c 3d 4h]
*** TURN *** [2c 3d 4h] [5s]
*** RIVER *** [2c 3d 4h 5s] [9c]
*** SHOW DOWN ***
Aster shows [Qd Qh]
Beryl shows [As Kc]
Beryl collected 0.55€ from pot
*** SUMMARY ***
Total pot 0.30€ | No rake
Board: [2c 3d 4h 5s 9c]
Seat 1: Aster (button) showed [Qd Qh]
Seat 2: Beryl (big blind) showed [As Kc] and won 0.55€
"""
        )
    return (
        header.replace("0.15€", "10€")
        + """Beryl posts big blind 0.40€
*** PRE-FLOP ***
Dealt to Aster [As Kc]
Cyra folds
Aster calls 0.40€
Beryl checks
*** FLOP *** [2c 3d 4h]
Beryl checks
Aster checks
*** TURN *** [2c 3d 4h] [5s]
Beryl checks
Aster checks
*** RIVER *** [2c 3d 4h 5s] [9c]
Beryl checks
Aster checks
*** SHOW DOWN ***
Beryl shows [Qd Qh]
Aster shows [As Kc]
Aster collected 0.80€ from pot
*** SUMMARY ***
Total pot 0.80€ | No rake
Board: [2c 3d 4h 5s 9c]
Seat 1: Aster showed [As Kc] and won 0.80€
Seat 2: Beryl (big blind) showed [Qd Qh]
Seat 3: Cyra (button) lost
"""
    )


@pytest.mark.parametrize(("short", "posts"), [(True, {"1": 15, "2": 40}), (False, {"2": 40})])
def test_short_and_absent_posts_match_replay(tmp_path, short, posts):
    source = _history(short)
    assert expected_posts(source) == posts
    root = Path(__file__).resolve().parents[1]
    result = run_worker(
        root, tmp_path / "worker", source, options={"repeat": True, "rebuild": True, "native_declared": True}
    )
    assert result["first_counts"] == [1, 0, 0, 0, 0], result
    assert result["repeat_counts"] == [0, 1, 0, 0, 0]
    assert result["first"] == result["reconnected"]
    assert replay_matches(posts, result["first"]) is True
    expected = {"1": (15, 0, -15), "2": (15, 30, 15)} if short else {"1": (40, 80, 40), "2": (40, 0, -40)}
    for seat, amounts in expected.items():
        metrics = result["first"]["players"][seat]["metrics"]
        assert tuple(metrics[key] for key in ("committed", "winnings", "totalProfit")) == amounts
    if short:
        for seat in ("1", "2"):
            metrics = result["first"]["players"][seat]["metrics"]
            assert metrics["street0VPI"] == metrics["street0Aggr"] == 0
    assert result["first"]["hud_cache"] == result["rebuilt"]["hud_cache"]
    assert result["first"]["hud_cache"]
    assert all(item["outcome"] == "unchanged" for item in reconcile_cache(result["first"]).values())
