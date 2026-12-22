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
FIXTURE_REL = FIXTURE.relative_to(ROOT).as_posix()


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

    report = runner.run(
        [runner.Selection("fpdb-native-fixtures", FIXTURE_REL)],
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


def test_all_417_persisted_rows_match_raw_action_open_limp_oracle(monkeypatch) -> None:
    source = FIXTURE.read_text(encoding="utf-8")
    expected: dict[tuple[str, str], tuple[int, int]] = {}
    for segment in source.split("PokerStars Game #")[1:]:
        hand_id = segment.split(":", 1)[0]
        body = "PokerStars Game #" + segment
        seat_names = {
            int(seat): name for seat, name in re.findall(r"^Seat (\d+): (.+?) \(\$[0-9.]+ in chips\)$", body, re.M)
        }
        eligible, limper = _raw_unopened_call_decisions(body)
        for seat, name in seat_names.items():
            expected[(hand_id, name)] = (int(seat in eligible), int(seat == limper))

    captured: list[dict[str, object]] = []
    original = runner._stats_battery

    def capture(db, scrub):
        result = original(db, scrub)
        cursor = db.get_cursor()
        cursor.execute(
            "SELECT h.siteHandNo, p.name, hp.street0OpenLimpChance, hp.street0OpenLimp, hp.cnt_gp_limp "
            "FROM HandsPlayers hp JOIN Hands h ON h.id = hp.handId "
            "JOIN Players p ON p.id = hp.playerId"
        )
        by_hand_player = {
            (str(hand_id), str(name)): (chance, open_limp, gp_limp)
            for hand_id, name, chance, open_limp, gp_limp in cursor.fetchall()
        }
        cursor.close()
        # Keep the extraction result count alongside a separate test-only join;
        # names and hand IDs never enter the corpus report.
        captured.append({"row_count": len(by_hand_player), "actual": by_hand_player})
        return result

    monkeypatch.setattr(runner, "_stats_battery", capture)
    report = runner.run(
        [runner.Selection("fpdb-native-fixtures", FIXTURE_REL)],
        registry=fetch.load_registry(),
        repository=ROOT,
        stats=True,
    )
    assert len(captured) == 1
    extracted = captured[0]
    actual = extracted["actual"]
    assert extracted["row_count"] == len(expected) == 417
    assert set(actual) == set(expected)
    for key, (chance_expected, done_expected) in expected.items():
        chance_actual, done_actual, gp_done_actual = actual[key]
        assert chance_actual == chance_expected, key
        assert done_actual == done_expected, key
        assert gp_done_actual == done_expected, key
    assert len(report["cases"]) == 78


def test_raw_free_bb_check_remains_an_rfi_opportunity() -> None:
    """The third seat's free check leaves Hero an independently legal raise."""
    source = FIXTURE.read_text(encoding="utf-8")
    segment = source.split("PokerStars Game #35825152132:", 1)[1].split("PokerStars Game #", 1)[0]
    body = "PokerStars Game #35825152132:" + segment
    actions = [
        line for line in body.split("*** HOLE CARDS ***", 1)[1].split("*** FLOP ***", 1)[0].splitlines() if ": " in line
    ]

    # Before Hero's decision, all earlier voluntary actions are folds or a
    # check; neither puts in a raise or removes the live, stack-backed caller.
    hero_index = next(i for i, line in enumerate(actions) if line.startswith("Hero: checks"))
    prior = actions[:hero_index]
    assert [line.split(": ", 1)[1].split()[0] for line in prior] == ["folds", "folds", "checks", "folds", "folds"]
    assert "Seat 6: Hero ($24.25 in chips)" in body
    assert "Seat 3: Andrey_UKRNA ($6 in chips)" in body
    assert not any(line.split(": ", 1)[1].startswith(("calls ", "raises ", "bets ")) for line in prior)
