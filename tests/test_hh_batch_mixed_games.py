"""Every game of HORSE and 8-Game in the Wave 1 scope goes through the real stages (#1625).

The hands are synthetic. Each file must validate, keep its game formats and
leave no source name or number behind.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from helpers import hh_synthetic as synthetic

from fpdb_3_legacy.hh_batch import client
from fpdb_3_legacy.hh_batch.contracts import BatchOptions
from fpdb_3_legacy.hh_batch.inventory import CONTRIBUTOR_GAMES

_TOURNAMENT = synthetic.TOURNAMENT_ID
_TABLE = f"{_TOURNAMENT} {synthetic.TABLE_NUMBER}"


def _hand(number: int, game: str, *lines: str, button: bool = False) -> str:
    header = (
        f"PokerStars Hand #99000000010{number:02d}: Tournament #{_TOURNAMENT}, {synthetic.BUY_IN} {game}"
        f" - Level III (40/80) - 2024/01/15 12:{number:02d}:00 ET"
    )
    table = f"Table '{_TABLE}' 8-max" + (" Seat #1 is the button" if button else "")
    seats = [f"Seat {seat}: {name} (1500 in chips)" for seat, name in enumerate(synthetic.PLAYERS, start=1)]
    return "\n".join([header, table, *seats, *lines]) + "\n"


_ANTES = tuple(f"{name}: posts the ante 5" for name in synthetic.PLAYERS)

RAZZ = _hand(
    1,
    "HORSE (Razz Limit)",
    *_ANTES,
    "*** 3rd STREET ***",
    "Dealt to Alice [Ad]",
    "Dealt to Bob [Jh]",
    "Dealt to Charlie [5c 9s 3h]",
    "Dealt to David [Qd]",
    "Dealt to Emma [8d]",
    "Bob: brings in for 10",
    "David: folds",
    "Emma: folds",
    "Alice: calls 10",
    "Charlie: raises 30 to 40",
    "Bob: folds",
    "Alice: calls 30",
    "*** 4th STREET ***",
    "Dealt to Alice [Ad] [2s]",
    "Dealt to Charlie [5c 9s 3h] [Kd]",
    "Alice: bets 40",
    "Charlie: folds",
    "Uncalled bet (40) returned to Alice",
    "Alice collected 115 from pot",
    "Alice: doesn't show hand",
    "*** SUMMARY ***",
    "Total pot 115 | Rake 0",
    "Seat 1: Alice collected (115)",
    "Seat 2: Bob folded on the 3rd Street",
    "Seat 3: Charlie folded on the 4th Street",
    "Seat 4: David folded on the 3rd Street (didn't bet)",
    "Seat 5: Emma folded on the 3rd Street (didn't bet)",
)

STUD_HILO = _hand(
    2,
    "HORSE (7 Card Stud Hi/Lo Limit)",
    *_ANTES,
    "*** 3rd STREET ***",
    "Dealt to Alice [Kd]",
    "Dealt to Bob [2h]",
    "Dealt to Charlie [As 3s 4d]",
    "Dealt to David [Qd]",
    "Dealt to Emma [8d]",
    "Bob: brings in for 10",
    "David: folds",
    "Emma: folds",
    "Alice: calls 10",
    "Charlie: calls 10",
    "*** 4th STREET ***",
    "Dealt to Alice [Kd] [Ks]",
    "Dealt to Bob [2h] [9c]",
    "Dealt to Charlie [As 3s 4d] [5h]",
    "Alice: bets 40",
    "Bob: folds",
    "Charlie: calls 40",
    "*** 5th STREET ***",
    "Dealt to Alice [Kd Ks] [7c]",
    "Dealt to Charlie [As 3s 4d 5h] [8c]",
    "Alice: checks",
    "Charlie: checks",
    "*** 6th STREET ***",
    "Dealt to Alice [Kd Ks 7c] [2d]",
    "Dealt to Charlie [As 3s 4d 5h 8c] [Jc]",
    "Alice: checks",
    "Charlie: checks",
    "*** RIVER ***",
    "Dealt to Charlie [As 3s 4d 5h 8c Jc] [Td]",
    "Alice: checks",
    "Charlie: checks",
    "*** SHOW DOWN ***",
    "Alice: shows [6h 6c Kd Ks 7c 2d Qs] (HI: two pair, Kings and Sixes)",
    "Charlie: shows [As 3s 4d 5h 8c Jc Td] (HI: high card Ace; LO: 8,5,4,3,A)",
    "Alice collected 68 from pot",
    "Charlie collected 67 from pot",
    "*** SUMMARY ***",
    "Total pot 135 | Rake 0",
    "Seat 1: Alice showed [6h 6c Kd Ks 7c 2d Qs] and won (68) with HI: two pair, Kings and Sixes",
    "Seat 2: Bob folded on the 4th Street",
    "Seat 3: Charlie showed [As 3s 4d 5h 8c Jc Td] and won (67) with LO: 8,5,4,3,A",
    "Seat 4: David folded on the 3rd Street (didn't bet)",
    "Seat 5: Emma folded on the 3rd Street (didn't bet)",
)

TRIPLE_DRAW = _hand(
    3,
    "8-Game (Triple Draw 2-7 Lowball Limit)",
    "Bob: posts small blind 20",
    "Charlie: posts big blind 40",
    "*** DEALING HANDS ***",
    "Dealt to Charlie [2s 4d 7h Kc Qd]",
    "David: folds",
    "Emma: folds",
    "Alice: calls 40",
    "Bob: folds",
    "Charlie: checks",
    "*** FIRST DRAW ***",
    "Charlie: discards 2 cards [Kc Qd]",
    "Dealt to Charlie [2s 4d 7h] [3c 8s]",
    "Alice: discards 2 cards",
    "Charlie: bets 40",
    "Alice: calls 40",
    "*** SECOND DRAW ***",
    "Charlie: stands pat",
    "Alice: discards 1 card",
    "Charlie: checks",
    "Alice: checks",
    "*** THIRD DRAW ***",
    "Charlie: stands pat",
    "Alice: stands pat",
    "Charlie: bets 80",
    "Alice: folds",
    "Uncalled bet (80) returned to Charlie",
    "Charlie collected 180 from pot",
    "Charlie: doesn't show hand",
    "*** SUMMARY ***",
    "Total pot 180 | Rake 0",
    "Seat 1: Alice (button) folded after the 3rd Draw",
    "Seat 2: Bob (small blind) folded before the Draw",
    "Seat 3: Charlie (big blind) collected (180)",
    "Seat 4: David folded before the Draw (didn't bet)",
    "Seat 5: Emma folded before the Draw (didn't bet)",
    button=True,
)

PLO = _hand(
    4,
    "8-Game (Omaha Pot Limit)",
    "Bob: posts small blind 20",
    "Charlie: posts big blind 40",
    "*** HOLE CARDS ***",
    "Dealt to Charlie [Ah Ad Kc Qc]",
    "David: folds",
    "Emma: folds",
    "Alice: raises 100 to 140",
    "Bob: folds",
    "Charlie: calls 100",
    "*** FLOP *** [As 7d 2c]",
    "Charlie: checks",
    "Alice: bets 200",
    "Charlie: raises 700 to 900",
    "Alice: folds",
    "Uncalled bet (700) returned to Charlie",
    "Charlie collected 700 from pot",
    "Charlie: doesn't show hand",
    "*** SUMMARY ***",
    "Total pot 700 | Rake 0",
    "Board [As 7d 2c]",
    "Seat 1: Alice (button) folded on the Flop",
    "Seat 2: Bob (small blind) folded before Flop",
    "Seat 3: Charlie (big blind) collected (700)",
    "Seat 4: David folded before Flop (didn't bet)",
    "Seat 5: Emma folded before Flop (didn't bet)",
    button=True,
)

NLHE_ALL_IN = _hand(
    5,
    "8-Game (Hold'em No Limit)",
    *_ANTES,
    "Bob: posts small blind 20",
    "Charlie: posts big blind 40",
    "*** HOLE CARDS ***",
    "Dealt to Charlie [Kh Kd]",
    "David: folds",
    "Emma: folds",
    "Alice: raises 1455 to 1495 and is all-in",
    "Bob: folds",
    "Charlie: calls 1455 and is all-in",
    "*** FLOP *** [2s 7d 9c]",
    "*** TURN *** [2s 7d 9c] [3h]",
    "*** RIVER *** [2s 7d 9c 3h] [Jd]",
    "*** SHOW DOWN ***",
    "Charlie: shows [Kh Kd] (a pair of Kings)",
    "Alice: shows [Ac Qs] (high card Ace)",
    "Charlie collected 3035 from pot",
    "*** SUMMARY ***",
    "Total pot 3035 | Rake 0",
    "Board [2s 7d 9c 3h Jd]",
    "Seat 1: Alice (button) showed [Ac Qs] and lost with high card Ace",
    "Seat 2: Bob (small blind) folded before Flop",
    "Seat 3: Charlie (big blind) showed [Kh Kd] and won (3035) with a pair of Kings",
    "Seat 4: David folded before Flop (didn't bet)",
    "Seat 5: Emma folded before Flop (didn't bet)",
    button=True,
)


@pytest.mark.parametrize(
    "hands",
    [
        pytest.param((synthetic.STUD_HI_HAND, RAZZ, STUD_HILO), id="horse-stud-games"),
        pytest.param((TRIPLE_DRAW, PLO, NLHE_ALL_IN), id="eight-game"),
    ],
)
def test_the_file_validates_and_keeps_no_source_identity(tmp_path: Path, hands: tuple[str, ...]) -> None:
    folder = tmp_path / "in"
    folder.mkdir()
    (folder / synthetic.HORSE_FILENAME).write_text("\n\n\n".join(hands) + "\n\n\n", encoding="utf-8")

    job = client.BatchJob.start_preview([folder], BatchOptions())
    try:
        preview = job.result(120)
        (result,) = preview.report.files
        assert preview.report.ready, [(f.code, f.hand_ordinal, dict(f.params)) for f in result.findings]
        assert result.hands == len(hands)
        assert set(result.games) <= set(CONTRIBUTOR_GAMES)
        text = (preview.staging_dir / "out" / result.output_name).read_text(encoding="utf-8")
    finally:
        job.close()

    assert not any(name in text for name in synthetic.PLAYERS)
    assert _TOURNAMENT not in text
    assert "99000000010" not in text
    assert text.count("PokerStars Hand #") == len(hands)
