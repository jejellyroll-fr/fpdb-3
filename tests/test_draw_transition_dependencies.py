"""Persisted action mutations must invalidate every dependent transition."""

from collections import Counter, defaultdict

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.research_draw_advantage import run_draw_advantage_research
from tests.helpers.declared_history import NATIVE_POKERSTARS
from tests.test_closure_wave1_1565_reconciliation import _keyed, _triple_with_raise
from tests.test_wave10_backend_parity import _config


def _targets(report):
    rows = [r for r in report.transition_ledger if r["database_hand_id"] == 1]
    call = next(r for r in rows if r["kind"] == "call_then_pat" and r["player_id"] == "Player2")
    other = next(r for r in rows if r["kind"] == "call_then_pat" and r["player_id"] == "Player3")
    pressure_row = next(r for r in rows if any(
        p["response_action_no"] == call["source_action_no"] for p in r["pressure_exposures"]
    ))
    pressure = next(p for p in pressure_row["pressure_exposures"] if p["response_action_no"] == call["source_action_no"])
    source = call["source_action_no"]
    companion = other["source_action_no"]
    prior = pressure_row["source_action_no"]
    return {
        "selected_call": (source, {source, prior}),
        "next_draw": (call["next_action_no"], {source, prior}),
        "pressure": (pressure["aggression_action_no"], {source, companion, prior}),
        "following_action": (companion, {companion}),
    }


def _import(db, config, tmp_path):
    source = tmp_path / "synthetic.txt"
    source.write_text("\n\n".join(_triple_with_raise(991000000002 + i) for i in range(2)), encoding="utf-8")
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = db
    importer.addImportFile(str(source), "PokerStars", source_declaration=NATIVE_POKERSTARS)
    assert importer.runImport()[0] == 2


def _report(db, filters=None):
    return run_draw_advantage_research(db, {"game": ["27_3draw"], **(filters or {})})


def _assert_projections(before, changed, removed):
    expected = [r for r in before.transition_ledger
                if r["database_hand_id"] != 1 or r["source_action_no"] not in removed]
    assert list(changed.transition_ledger) == expected
    assert list(changed.transition_details) == [
        r for r in before.transition_details if r["decision_id"][0] != 1 or r["decision_id"][3] not in removed
    ]
    a, b = _keyed(before), _keyed(changed)
    assert not b.keys() - a.keys() and all(a[k] == v for k, v in b.items())
    assert [r for r in changed.decision_ledger if r["database_hand_id"] == 2] == [
        r for r in before.decision_ledger if r["database_hand_id"] == 2
    ]


def _assert_transition_groups(report):
    rates = defaultdict(Counter)
    breakdown = defaultdict(Counter)
    identities = set()
    for row in report.transition_ledger:
        common = (row["variant"], row["rule_version"], row["draw_number"])
        kind, outcome = row["kind"], row["outcome"]
        identity = (row["database_hand_id"], row["player_id"], row["source_action_no"], kind)
        assert identity not in identities
        identities.add(identity)
        if kind == "call_then_pat":
            metrics = [(kind, row["facing_kind"] or "unknown")]
            key = (*common, row["facing_kind"], row["previous_count"], row["bettor_next_count"], row["bettor_final_action"])
            counts = breakdown[key]
            counts["decisions"] += 1
            counts["numerator"] += outcome == "pat"
            counts["denominator"] += outcome in {"pat", "break"}
        else:
            metrics = [("break_pat", "all")]
            rates.setdefault((*common, "break_pat_vs_raise", "all"), Counter())
            if row["pressure_exposures"]:
                metrics.append(("break_pat_vs_raise", "all"))
        for metric, facing in metrics:
            counts = rates[(*common, metric, facing)]
            counts["decisions"] += 1
            counts["numerator"] += outcome == ("pat" if metric == "call_then_pat" else "break")
            counts["denominator"] += outcome in {"pat", "break"}
            counts["unknown"] += outcome in {"unknown", "unknown_position"}
            counts["folds"] += outcome == "fold"
            counts["terminal"] += outcome == "terminal"
            counts["excluded"] += outcome == "not_in_position"
            counts["pat"] += outcome == "pat"
            counts["breaks"] += outcome == "break"
            counts["all_in"] += bool(row["all_in"])
            counts["exposures"] += len(row["pressure_exposures"])
            for pressure in row["pressure_exposures"]:
                counts["exposure_" + pressure["kind"]] += 1
        if kind == "call_then_pat":
            counts = breakdown[key]
            counts["unknown"] += outcome in {"unknown", "unknown_position"}
            counts["excluded"] += outcome not in {"pat", "break", "unknown", "unknown_position"}
    actual_rates = {
        tuple(r[k] for k in ("variant", "rule_version", "draw_number", "metric", "facing_kind")): r
        for r in report.transition_rates
    }
    actual_breakdown = {
        tuple(r[k] for k in ("variant", "rule_version", "draw_number", "facing_kind",
                             "previous_count", "bettor_next_count", "bettor_final_action")): r
        for r in report.transition_breakdown
    }
    fields = (
        (rates, actual_rates, ("decisions", "numerator", "denominator", "unknown", "folds", "terminal",
                              "excluded", "pat", "breaks", "all_in", "exposures", "exposure_raise",
                              "exposure_check_raise", "exposure_reraise")),
        (breakdown, actual_breakdown, ("decisions", "numerator", "denominator", "unknown", "excluded")),
    )
    for expected, actual, names in fields:
        assert expected.keys() == actual.keys()
        for key, counts in expected.items():
            assert all(actual[key][field] == counts[field] for field in names)


@pytest.mark.parametrize("case", ["selected_call", "next_draw", "pressure", "following_action"])
def test_transition_dependencies_after_persisted_edit(tmp_path, case):
    config = _config(tmp_path, "sqlite")
    db = Database(config)
    db.recreate_tables()
    try:
        _import(db, config, tmp_path)
        before = _report(db)
        action, removed = _targets(before)[case]
        cursor = db.get_cursor()
        cursor.execute("SELECT a.id, a.streetActionNo, p.name FROM HandsActions a "
                       "JOIN Players p ON p.id=a.playerId WHERE a.handId=? AND a.actionNo=?", (1, action))
        row_id, original, actor = cursor.fetchall()[0]
        cursor.execute("UPDATE HandsActions SET streetActionNo=? WHERE id=?", (original + 1000, row_id))
        db.commit()
        db.disconnect()
        db = Database(config)
        try:
            changed = _report(db)
            assert [(r["database_hand_id"], r["player_id"], r["action_no"])
                    for r in changed.coverage["unreconciled_decisions"]] == [(1, actor, action)]
            _assert_projections(before, changed, removed)
            _assert_transition_groups(before)
            _assert_transition_groups(changed)
            a, b = _keyed(before), _keyed(changed)
            assert all(k[3] == action for k in a.keys() - b.keys())
            filtered_round = _report(db, {"draw_number": [2, 2]})
            _assert_transition_groups(filtered_round)
            assert list(filtered_round.transition_ledger) == [r for r in changed.transition_ledger if r["draw_number"] == 2]
            filtered = _report(db, {"draw_number": [99, 99]})
            assert not filtered.decision_ledger and not filtered.transition_ledger and not filtered.transition_details
            assert filtered.coverage["unreconciled_decisions"] == changed.coverage["unreconciled_decisions"]
        finally:
            cursor = db.get_cursor()
            cursor.execute("UPDATE HandsActions SET streetActionNo=? WHERE id=?", (original, row_id))
            db.commit()
            db.disconnect()
            db = Database(config)
        assert _report(db).as_dict() == before.as_dict()
    finally:
        db.disconnect()
