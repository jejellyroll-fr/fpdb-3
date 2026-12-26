"""Pinned native opponent controls for #1564, independent of report totals."""

from pathlib import Path

import pytest

from fpdb_3_legacy import Configuration
from fpdb_3_legacy.KingsClubToFpdb import KingsClub
from fpdb_3_legacy.MergeToFpdb import Merge
from fpdb_3_legacy.research_draw_advantage import analyze_draw_advantage_hands

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    ("parser", "path", "action", "draw", "expected"),
    [
        (
            KingsClub,
            "KingsClub/Draw/A5-3-Draw-Limit-USD-44-88-202010.txt",
            22,
            1,
            {("Player2", 1, 2, "hero_fewer"), ("Player3", 1, 0, "hero_more")},
        ),
        (
            KingsClub,
            "KingsClub/Draw/A5-3-Draw-Limit-USD-44-88-202010.txt",
            29,
            2,
            {("Player2", 1, 1, "equal"), ("Player3", 1, 0, "hero_more")},
        ),
        (Merge, "Merge/Draw/A5-3-Draw-Limit-USD-0.50-1-201105.Sample.txt", 19, 3, {("Player3", 1, None, "unknown")}),
    ],
)
def test_native_pairwise_keys(parser, path, action, draw, expected):
    config = Configuration.Config(file=str(ROOT / "HUD_config.xml.example"))
    (hand,) = parser(
        config=config, in_path=str(ROOT / "regression-test-files/cash" / path), autostart=True
    ).getProcessedHands()
    report = analyze_draw_advantage_hands({81: hand})
    cells = [
        c
        for group in report.draw_matrix
        for c in group["pairwise_cells"]
        if c["player_id"] == "Hero" and c["draw_number"] == draw and c["decision_id"][4] == action
    ]
    assert len(cells) == len(expected)
    assert {(c["opponent_id"], c["hero_count"], c["opponent_count"], c["outcome"]) for c in cells} == expected

    if action == 22:
        # Preserve the totals while exchanging opponent ownership.
        original = [(c["opponent_id"], c["hero_count"], c["opponent_count"], c["outcome"]) for c in cells]
        a, b = original
        mutations = [
            [(b[0], *a[1:]), (a[0], *b[1:])],
            [a],
            [a, b, a],
            [(a[0], a[1], 4, "hero_fewer"), b],
        ]
        for mutant in mutations:
            with pytest.raises(AssertionError):
                assert len(mutant) == len(expected) and set(mutant) == expected
