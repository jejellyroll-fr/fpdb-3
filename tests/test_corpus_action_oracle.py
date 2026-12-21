"""Independent ordered-action checks for the PokerStars statistical fixture.

This reference uses the hand-history text and seat/action order. It does not
call DerivedStats to decide eligibility.
"""

from __future__ import annotations

import re
from pathlib import Path

from tests.test_corpus_stats import _raw_unopened_call_decisions
from tools.corpus import fetch
from tools.corpus import run as runner

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "regression-test-files/cash/Stars/Flop/NLHE-6max-USD-0.05-0.10-200911.txt"


def test_all_78_raw_hands_reconstruct_open_limp_decisions_and_match_persisted_totals() -> None:
    source = FIXTURE.read_text(encoding="utf-8")
    segments = source.split("PokerStars Game #")[1:]
    assert len(segments) == 78

    expected_by_hand: dict[str, tuple[list[int], int | None]] = {}
    row_count = 0
    for segment in segments:
        hand_id = segment.split(":", 1)[0]
        body = "PokerStars Game #" + segment
        seats = re.findall(r"^Seat (\d+): .+? \(\$[0-9.]+ in chips\)$", body, re.M)
        row_count += len(seats)
        expected_by_hand[hand_id] = _raw_unopened_call_decisions(body)

    assert row_count == 417
    assert sum(len(eligible) for eligible, _ in expected_by_hand.values()) == 230
    assert sum(limper is not None for _, limper in expected_by_hand.values()) == 32

    fixture_rel = str(FIXTURE.relative_to(ROOT))
    report = runner.run(
        [runner.Selection("fpdb-native-fixtures", fixture_rel)],
        registry=fetch.load_registry(),
        repository=ROOT,
        stats=True,
    )
    assert len(report["cases"]) == 78
    assert report["stats"]["invariants"]["checked_hand_player_rows"] == row_count
    for stage in ("by_position_before_rebuild", "by_position_after_rebuild"):
        totals = report["stats"]["invariants"][stage]
        for metric in ("open_limp", "gp_limp"):
            observed = tuple(
                sum(position.get(metric, {}).get(counter, 0) for position in totals.values())
                for counter in ("done", "eligible")
            )
            assert observed == (32, 230), (stage, metric, observed)
