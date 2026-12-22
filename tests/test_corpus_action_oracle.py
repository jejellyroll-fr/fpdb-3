"""Independent ordered-action checks for the PokerStars statistical fixture.

This reference uses the hand-history text and seat/action order. It does not
call DerivedStats to decide eligibility.
"""

from __future__ import annotations

import re
from decimal import Decimal as D
from pathlib import Path

from tests.test_corpus_stats import _raw_unopened_call_decisions
from tools.corpus import fetch
from tools.corpus import run as runner

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "regression-test-files/cash/Stars/Flop/NLHE-6max-USD-0.05-0.10-200911.txt"
FIXTURE_REL = FIXTURE.relative_to(ROOT).as_posix()


def _raw_rfi_decisions(hand_text):
    """Derive first-in raise chance/action from raw stacks and preflop order.

    This fixture oracle does not call DerivedStats or a production eligibility
    helper. It is intentionally limited to the fixture's ordinary NLHE blinds.
    """
    seats = {
        name: (int(seat), D(stack))
        for seat, name, stack in re.findall(r"^Seat (\d+): (.+?) \(\$([0-9.]+) in chips\)$", hand_text, re.M)
    }
    posted: dict[str, D] = {}
    preflop = hand_text.split("*** FLOP ***", 1)[0]
    before_hole, _, action_text = preflop.partition("*** HOLE CARDS ***")
    for line in before_hole.splitlines():
        match = re.match(r"^(.+): posts (?:small|big) blind \$([0-9.]+)", line)
        if match and match.group(1) in seats:
            posted[match.group(1)] = posted.get(match.group(1), D(0)) + D(match.group(2))

    remaining = {name: stack - posted.get(name, D(0)) for name, (_seat, stack) in seats.items()}
    live_price = max(posted.values(), default=D(0))
    folded: set[str] = set()
    decisions = {name: [0, 0] for name in seats}
    for line in action_text.splitlines():
        if ": " not in line:
            continue
        name, action = line.split(": ", 1)
        if name not in seats or action.startswith("posts "):
            continue
        owed = max(D(0), live_price - posted.get(name, D(0)))
        has_responder = any(other != name and other not in folded and remaining[other] > D(0) for other in seats)
        can_raise = remaining[name] > owed and has_responder
        if can_raise:
            decisions[name][0] = 1
        if action.startswith("folds"):
            folded.add(name)
        elif action.startswith(("calls ", "raises ", "bets ", "completes ")):
            if can_raise and action.startswith(("raises ", "bets ", "completes ")):
                decisions[name][1] = 1
            break
    return decisions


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


<<<<<<< HEAD
def test_all_417_rfi_rows_and_incremental_rebuilt_cache_match_raw_order(monkeypatch) -> None:  # noqa: C901
=======
def test_all_417_rfi_rows_and_incremental_rebuilt_cache_match_raw_order(monkeypatch) -> None:
>>>>>>> origin/development
    source = FIXTURE.read_text(encoding="utf-8")
    expected: dict[tuple[str, str], tuple[int, int]] = {}
    for segment in source.split("PokerStars Game #")[1:]:
        hand_id = segment.split(":", 1)[0]
        body = "PokerStars Game #" + segment
        decisions = _raw_rfi_decisions(body)
        for name, pair in decisions.items():
            expected[(hand_id, name)] = (pair[0], pair[1])
    assert len(expected) == 417

    captured: list[dict[str, object]] = []
    original = runner._stats_battery

    def rfi_cache_totals(db):
        cursor = db.get_cursor()
        cursor.execute(
            "SELECT p.name, SUM(hc.raiseFirstInChance), SUM(hc.raisedFirstIn) "
            "FROM HudCache hc JOIN Players p ON p.id=hc.playerId GROUP BY p.name"
        )
<<<<<<< HEAD
        totals = {}
        for name, chance, done in cursor.fetchall():
            assert chance is not None and done is not None, f"missing RFI cache counters for {name}"
            totals[str(name)] = (int(chance), int(done))
=======
        totals = {str(name): (int(chance or 0), int(done or 0)) for name, chance, done in cursor.fetchall()}
>>>>>>> origin/development
        cursor.close()
        return totals

    def capture(db, scrub):
        cache_before = rfi_cache_totals(db)
        result = original(db, scrub)
<<<<<<< HEAD
        db.rebuild_cache(None, None, "HudCache")
=======
>>>>>>> origin/development
        cache_after = rfi_cache_totals(db)
        cursor = db.get_cursor()
        cursor.execute(
            "SELECT h.siteHandNo, p.name, hp.raiseFirstInChance, hp.raisedFirstIn "
            "FROM HandsPlayers hp JOIN Hands h ON h.id=hp.handId "
            "JOIN Players p ON p.id=hp.playerId"
        )
<<<<<<< HEAD
        actual = {}
        for hand_id, name, chance, done in cursor.fetchall():
            assert chance is not None and done is not None, f"missing RFI counters for {hand_id}/{name}"
            actual[(str(hand_id), str(name))] = (int(chance), int(done))
=======
        actual = {
            (str(hand_id), str(name)): (int(chance or 0), int(done or 0))
            for hand_id, name, chance, done in cursor.fetchall()
        }
>>>>>>> origin/development
        cursor.close()
        captured.append({"actual": actual, "cache_before": cache_before, "cache_after": cache_after})
        return result

    monkeypatch.setattr(runner, "_stats_battery", capture)
    report = runner.run(
        [runner.Selection("fpdb-native-fixtures", FIXTURE_REL)],
        registry=fetch.load_registry(),
        repository=ROOT,
        stats=True,
    )
    assert len(report["cases"]) == 78
    assert len(captured) == 1
    actual = captured[0]["actual"]
    cache_before = captured[0]["cache_before"]
    cache_after = captured[0]["cache_after"]
    assert actual == expected

    expected_by_player: dict[str, list[int]] = {}
    for (_hand_id, name), (chance, done) in expected.items():
        totals = expected_by_player.setdefault(name, [0, 0])
        totals[0] += chance
        totals[1] += done
    assert cache_before == {name: tuple(totals) for name, totals in expected_by_player.items()}
    assert cache_after == cache_before
    assert sum(pair[0] for pair in expected_by_player.values()) == 236


<<<<<<< HEAD
def test_all_417_vpip_and_pfr_events_match_raw_preflop_actions(monkeypatch) -> None:  # noqa: C901, PLR0915
=======
def test_all_417_vpip_and_pfr_events_match_raw_preflop_actions(monkeypatch) -> None:
>>>>>>> origin/development
    """Check two persisted event counters directly against the hand text."""
    source = FIXTURE.read_text(encoding="utf-8")
    expected: dict[tuple[str, str], tuple[int, int]] = {}
    for segment in source.split("PokerStars Game #")[1:]:
        hand_id = segment.split(":", 1)[0]
        body = "PokerStars Game #" + segment
        players = {name for _seat, name in re.findall(r"^Seat (\d+): (.+?) \(\$[0-9.]+ in chips\)$", body, re.M)}
        preflop = body.split("*** HOLE CARDS ***", 1)[1].split("*** FLOP ***", 1)[0]
        actions = {name: [] for name in players}
        for line in preflop.splitlines():
            if ": " not in line:
                continue
            name, action = line.split(": ", 1)
            if name in actions and action.startswith(("calls ", "raises ", "bets ", "completes ")):
                actions[name].append(action.split(None, 1)[0])
        for name, player_actions in actions.items():
            expected[(hand_id, name)] = (
                int(bool(player_actions)),
                int(any(action in {"raises", "bets", "completes"} for action in player_actions)),
            )
    assert len(expected) == 417

    captured: list[dict[str, object]] = []
    original = runner._stats_battery

    def done_totals(db):
        cursor = db.get_cursor()
        cursor.execute(
            "SELECT p.name, SUM(hc.street0VPI), SUM(hc.street0Aggr) "
            "FROM HudCache hc JOIN Players p ON p.id=hc.playerId GROUP BY p.name"
        )
<<<<<<< HEAD
        totals = {}
        for name, vpip, pfr in cursor.fetchall():
            assert vpip is not None and pfr is not None, f"missing VPIP/PFR cache counters for {name}"
            totals[str(name)] = (int(vpip), int(pfr))
=======
        totals = {str(name): (int(vpip or 0), int(pfr or 0)) for name, vpip, pfr in cursor.fetchall()}
>>>>>>> origin/development
        cursor.close()
        return totals

    def capture(db, scrub):
        cache_before = done_totals(db)
        result = original(db, scrub)
<<<<<<< HEAD
        db.rebuild_cache(None, None, "HudCache")
=======
>>>>>>> origin/development
        cache_after = done_totals(db)
        cursor = db.get_cursor()
        cursor.execute(
            "SELECT h.siteHandNo, p.name, hp.street0VPI, hp.street0Aggr "
            "FROM HandsPlayers hp JOIN Hands h ON h.id=hp.handId "
            "JOIN Players p ON p.id=hp.playerId"
        )
<<<<<<< HEAD
        actual = {}
        for hand_id, name, vpip, pfr in cursor.fetchall():
            assert vpip is not None and pfr is not None, f"missing VPIP/PFR counters for {hand_id}/{name}"
            actual[(str(hand_id), str(name))] = (int(vpip), int(pfr))
=======
        actual = {
            (str(hand_id), str(name)): (int(vpip or 0), int(pfr or 0)) for hand_id, name, vpip, pfr in cursor.fetchall()
        }
>>>>>>> origin/development
        cursor.close()
        captured.append({"actual": actual, "cache_before": cache_before, "cache_after": cache_after})
        return result

    monkeypatch.setattr(runner, "_stats_battery", capture)
    report = runner.run(
        [runner.Selection("fpdb-native-fixtures", FIXTURE_REL)],
        registry=fetch.load_registry(),
        repository=ROOT,
        stats=True,
    )
    assert len(report["cases"]) == 78
    assert len(captured) == 1
    actual = captured[0]["actual"]
    assert actual == expected

    expected_by_player: dict[str, list[int]] = {}
    for (_hand_id, name), (vpip, pfr) in expected.items():
        totals = expected_by_player.setdefault(name, [0, 0])
        totals[0] += vpip
        totals[1] += pfr
    expected_cache = {name: tuple(totals) for name, totals in expected_by_player.items()}
    assert captured[0]["cache_before"] == expected_cache
    assert captured[0]["cache_after"] == expected_cache


def test_raw_rfi_oracle_rejects_call_only_stack_and_stops_after_first_call() -> None:
    """Actor and amount-to-call controls guard the independent raw oracle."""
    call_only = """PokerStars Game #1: Hold'em No Limit ($0.05/$0.10 USD)
Seat 1: UTG ($0.10 in chips)
Seat 2: CO ($1.00 in chips)
Seat 3: BTN ($1.00 in chips)
Seat 4: SB ($1.00 in chips)
Seat 5: BB ($1.00 in chips)
SB: posts small blind $0.05
BB: posts big blind $0.10
*** HOLE CARDS ***
UTG: folds
CO: calls $0.10
BTN: folds
*** FLOP *** [2c 3d 4h]
"""
    decisions = _raw_rfi_decisions(call_only)

    # UTG has only enough remaining chips to call the live price, so it has no
    # raise opportunity. CO can raise at its decision, but calling closes RFI;
    # BTN must not inherit a first-in opportunity after that call.
    assert decisions["UTG"] == [0, 0]
    assert decisions["CO"] == [1, 0]
    assert decisions["BTN"] == [0, 0]
    assert sum(value[0] for value in decisions.values()) == 1
