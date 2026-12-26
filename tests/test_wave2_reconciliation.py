"""Independent decision comparisons and a disposable SQLite consumer check."""

from dataclasses import replace
from pathlib import Path

import pytest

from tools.corpus.wave2_reconciliation import (
    Counts,
    DecisionKey,
    Evidence,
    State,
    aggregate,
    first_difference,
    reconcile,
    summarize,
)


def _row(action, *, room="Stars", seat=2, state=State.ELIGIBLE, done=False, **facts):
    key = DecisionKey(room, "99000000005", "NLHE", seat, 0, action, "opener_4bet", "v1")
    return Evidence(key, {"state": state, "done": done, "version": "v1", **facts})


def test_compensating_swap_is_detected_before_aggregation():
    expected = [_row(4, done=True), _row(8, done=False)]
    actual = [_row(4, done=False), _row(8, done=True)]
    assert aggregate(expected, grain="decision") == aggregate(actual, grain="decision")
    differences = reconcile(expected, actual, fields=["state", "done"])
    assert [(d.key.action_no, d.field) for d in differences] == [(4, "done"), (8, "done")]
    assert first_difference(expected, actual, fields=["done"]).key.action_no == 4


def test_source_wager_version_and_missing_information_are_distinct():
    expected = [_row(4, facing_actor=3, facing_action=3, version="v2", stack=100)]
    actual = [_row(4, facing_actor=4, facing_action=3, version="v1", stack=None)]
    differences = reconcile(expected, actual, fields=["facing_actor", "facing_action", "version", "stack"])
    assert {d.field for d in differences} == {"facing_actor", "version", "stack"}
    unknown = _row(4, state=State.UNKNOWN, done=None)
    zero = _row(4, state=State.EXCLUDED, done=False)
    assert {d.field for d in reconcile([unknown], [zero], fields=["state", "done"])} == {"state", "done"}
    assert reconcile([unknown], [unknown], fields=["missing"])[0].actual == {"availability": "missing"}


def test_site_seat_action_and_duplicates_do_not_join():
    expected = [_row(4), _row(8), _row(4, room="GG")]
    actual = [_row(4), _row(4), _row(8, seat=3), _row(4, room="GG")]
    differences = reconcile(expected, actual, fields=["done"])
    assert {d.field for d in differences} == {"duplicate_actual", "decision"}
    assert {d.key.action_no for d in differences if d.field == "decision"} == {8}
    with pytest.raises(ValueError, match="duplicate"):
        aggregate(actual, grain="hand")


def test_hand_and_decision_grains_preserve_unknowns():
    rows = [_row(4, done=True), _row(8, done=False)]
    decision = next(iter(aggregate(rows, grain="decision").values()))
    hand = next(iter(aggregate(rows, grain="hand").values()))
    assert decision == Counts(1, 2, 0, 0, 0)
    assert hand == Counts(1, 1, 0, 0, 0)
    unavailable = _row(9, state=State.UNKNOWN, done=None)
    partial = next(iter(aggregate([*rows, unavailable], grain="hand").values()))
    assert partial.unknown == 1
    assert partial.rate is None
    assert next(iter(aggregate([unavailable], grain="decision").values())).rate is None
    assert next(iter(aggregate([_row(4)], grain="decision").values())).rate == 0
    with pytest.raises(ValueError, match="unavailable"):
        aggregate([_row(9, state=State.UNKNOWN, done=False)], grain="decision")


def test_summary_keeps_room_variant_position_and_statistic():
    rows = [_row(4, done=True, position="BTN"), _row(8, position="BTN"), _row(4, room="GG", position="BTN")]
    summary = summarize(rows, grain="decision")
    assert summary[("Stars", "NLHE", "BTN", "opener_4bet", "v1")] == Counts(1, 2, 0, 0, 0)
    assert summary[("GG", "NLHE", "BTN", "opener_4bet", "v1")] == Counts(0, 1, 0, 0, 0)
    with pytest.raises(ValueError, match="position"):
        summarize([_row(4, position="BTN"), _row(8, position="SB")], grain="hand")


def test_different_rule_versions_never_merge():
    first = _row(4, done=True, position="BTN")
    second = replace(first, key=replace(first.key, rule_version="v2"))
    assert {d.field for d in reconcile([first], [second], fields=["done"])} == {"decision"}
    assert len(aggregate([first, second], grain="hand")) == 2
    assert len(summarize([first, second], grain="hand")) == 2


def _synthetic_hand(number, stack):
    all_in = " and is all-in" if stack == "1" else ""
    return f"""PokerStars Game #{number}: Hold\u0027em No Limit ($0.05/$0.10 USD) - 2009/11/25 6:21:05 ET
Table \u0027Wave 2\u0027 6-max Seat #2 is the button
Seat 1: Co ($10 in chips)
Seat 2: Btn ($10 in chips)
Seat 3: Small ($10 in chips)
Seat 4: Big (${stack} in chips)
Small: posts small blind $0.05
Big: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Btn [4c 8h]
Co: folds
Btn: raises $0.20 to $0.30
Small: folds
Big: raises $0.70 to $1{all_in}
Btn: folds
Uncalled bet ($0.70) returned to Big
Big collected $0.65 from pot
*** SUMMARY ***
Total pot $0.65 | Rake $0
Seat 1: Co folded before Flop
Seat 2: Btn folded before Flop
Seat 3: Small folded before Flop
Seat 4: Big collected ($0.65)
"""


def test_sqlite_hand_flags_and_hud_match_independent_paired_expectations(tmp_path):
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.Importer import Importer
    from tests.helpers import analytics_golden as golden

    example = Path(__file__).resolve().parents[1] / "HUD_config.xml.example"
    config = golden.build_config(tmp_path, config_file=example)
    database = Database(config)
    database.recreate_tables()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database.disconnect()
    importer.database = database
    try:
        # Only the opponent stack differs. The opener folds in both cases.
        expected = {"99000000005": (0, 0, 1, 1), "99000000015": (1, 0, 1, 1)}
        for number, stack in (("99000000005", "1"), ("99000000015", "10")):
            path = tmp_path / f"synthetic-{number}.txt"
            path.write_text(_synthetic_hand(number, stack), encoding="utf-8")
            assert importer.addImportFile(str(path), "PokerStars")
            assert importer.runImport()[0] == 1

        def check():
            cursor = database.get_cursor()
            cursor.execute(
                """SELECT h.siteHandNo, hp.street0_4BChance, hp.street0_4BDone,
                          hp.street0_FoldTo3BChance, hp.street0_FoldTo3BDone
                   FROM HandsPlayers hp JOIN Hands h ON h.id = hp.handId
                   JOIN Players p ON p.id = hp.playerId WHERE p.name = ?""",
                ("Btn",),
            )
            assert {str(row[0]): tuple(row[1:]) for row in cursor.fetchall()} == expected
            cursor.execute(
                """SELECT sum(hc.street0_4BChance), sum(hc.street0_4BDone),
                          sum(hc.street0_FoldTo3BChance), sum(hc.street0_FoldTo3BDone)
                   FROM HudCache hc JOIN Players p ON p.id = hc.playerId WHERE p.name = ?""",
                ("Btn",),
            )
            assert tuple(cursor.fetchone()) == (1, 0, 2, 2)

        check()
        # A compensated swap leaves the HUD total unchanged. The per-hand
        # comparison must still identify the wrong source hand.
        cursor = database.get_cursor()
        cursor.execute(
            """UPDATE HandsPlayers SET street0_4BChance = NOT street0_4BChance
               WHERE playerId = (SELECT id FROM Players WHERE name = ?)
                 AND handId IN (SELECT id FROM Hands WHERE siteHandNo IN (?, ?))""",
            ("Btn", "99000000005", "99000000015"),
        )
        try:
            with pytest.raises(AssertionError):
                check()
        finally:
            database.rollback()
        check()
        database.rebuild_cache(None, None, "HudCache")
        check()
    finally:
        importer.database = None
        importer.close()
        database.disconnect()


def test_evidence_key_keeps_global_action_number():
    original = _row(12, street_index=2)
    wrong = replace(original, key=replace(original.key, action_no=2))
    assert {d.field for d in reconcile([original], [wrong], fields=["street_index"])} == {"decision"}


def test_conflicting_duplicates_report_the_conflicting_fact():
    first = _row(4, done=False)
    duplicate = _row(4, done=True)
    differences = reconcile([first], [first, duplicate], fields=["done"])
    assert {(d.field, d.expected, d.actual) for d in differences} == {
        ("duplicate_actual", False, True), ("duplicate_actual_done", False, True)
    }


def test_cli_does_not_export_identifiers_or_facts(tmp_path, monkeypatch, capsys):
    import json

    from tools.corpus.wave2_reconciliation import main

    key = {"room": "private-room", "hand": "private-hand", "variant": "NLHE", "seat": 2,
           "street": 0, "action_no": 1, "statistic": "rfi", "rule_version": "v1"}
    first, second = tmp_path / "expected.json", tmp_path / "actual.json"
    first.write_text(json.dumps([{"key": key, "facts": {"done": "private-value"}}]))
    second.write_text(json.dumps([{"key": key, "facts": {"done": False}}]))
    monkeypatch.setattr("sys.argv", ["reconcile", str(first), str(second), "--field", "done"])
    assert main() == 1
    output = capsys.readouterr().out
    assert "private" not in output
    assert json.loads(output) == [{"decision": 1, "field": "done"}]


def test_difference_order_is_stable_across_variants_and_versions():
    first = _row(4, done=True)
    second = replace(first, key=replace(first.key, variant="PLO4", rule_version="v2"))
    third = replace(first, key=replace(first.key, rule_version="v2"))
    rows = [first, second, third]
    forward = reconcile(rows, [], fields=["done"])
    backward = reconcile(list(reversed(rows)), [], fields=["done"])
    assert [d.key for d in forward] == [d.key for d in backward]


def test_first_difference_uses_explicit_source_chronology_and_layer():
    later = replace(_row(4), key=replace(_row(4).key, hand="100"))
    earlier = replace(_row(8), key=replace(_row(8).key, hand="900"))
    order = {("Stars", "900"): 1, ("Stars", "100"): 2}
    first = first_difference([later, earlier], [], fields=["done"], hand_order=order, layer="persisted")
    assert first.key.hand == "900"
    assert first.layer == "persisted"
    with pytest.raises(ValueError, match="chronology"):
        first_difference([later, earlier], [], fields=["done"])
    with pytest.raises(ValueError, match="chronology"):
        reconcile([later, earlier], [], fields=["done"], hand_order={("Stars", "900"): 1})


def test_each_wager_fact_is_compared_without_changing_decision_identity():
    facts = {"wager_id": "w1", "observed_response": "fold", "eligible_actions": ("fold",), "reason": "limited"}
    expected = _row(4, **facts)
    actual = _row(4, **{**facts, "wager_id": "w2", "observed_response": "call", "eligible_actions": ("call",),
                        "reason": "other"})
    differences = reconcile([expected], [actual], fields=facts, layer="facts")
    assert {d.field for d in differences} == set(facts)
    assert {d.layer for d in differences} == {"facts"}
