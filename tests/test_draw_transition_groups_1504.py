"""Reconcile Draw transition groups and drill-down after SQL restart (#1504)."""

import os
import tempfile
from collections import Counter, defaultdict
from contextlib import ExitStack
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from tests.helpers.analytics_golden import build_config
from tests.test_draw_transition_dependencies import (
    _assert_transition_groups,
    _import,
    _report,
    _targets,
)

ROOT = Path(__file__).resolve().parents[1]
ENGINES = ["sqlite", *filter(None, os.environ.get("FPDB_ADMISSION_ENGINES", "").split(","))]


def _assert_details(report):
    expected = {}
    for row in report.transition_ledger:
        metrics = (["break_pat"] + (["break_pat_vs_raise"] if row["pressure_exposures"] else [])
                   if row["kind"] == "break_pat" else ["call_then_pat_facing_" + (row["facing_kind"] or "unknown")])
        for metric in metrics:
            key = (row["database_hand_id"], row["player_id"], row["draw_number"], row["source_action_no"], metric)
            assert key not in expected
            outcome = row["outcome"]
            state = ("eligible" if outcome in {"pat", "break"} else
                     "unknown" if outcome in {"unknown", "unknown_position"} else "unsupported")
            success = outcome == ("pat" if row["kind"] == "call_then_pat" else "break") if state == "eligible" else None
            expected[key] = (state, success)

    actual = {}
    groups = defaultdict(Counter)
    for detail in report.transition_details:
        key = (*detail["decision_id"], detail["metric"])
        assert key not in actual
        actual[key] = (detail["state"], detail["numerator"])
        group = groups[(detail["variant"], detail["rule_version"], detail["draw_number"], detail["metric"])]
        group["numerator"] += detail["numerator"] is True
        group["denominator"] += detail["state"] == "eligible"
        group["unknown"] += detail["state"] == "unknown"
        group["unsupported"] += detail["state"] == "unsupported"
    assert actual == expected
    for rate in report.transition_rate_rows:
        key = (rate.variant, rate.rule_version, rate.draw_number, rate.metric)
        counts = groups.pop(key, Counter())
        assert (rate.numerator, rate.denominator, rate.unknown, rate.unsupported) == tuple(
            counts[field] for field in ("numerator", "denominator", "unknown", "unsupported"))
    assert not groups


@pytest.mark.parametrize("backend", ENGINES)
def test_grouped_transition_counts_after_restart_and_pressure_edit(tmp_path, backend):  # noqa: PLR0915 - existing cohesive routine
    if backend not in {"sqlite", "postgresql", "mariadb", "mysql"}:
        pytest.fail("Unsupported disposable backend")
    with ExitStack() as stack:
        config = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
        if backend != "sqlite":
            from tools.wave9_database_parity import _server

            folder = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-groups-", dir="/tmp"))
            params = stack.enter_context(_server(backend, Path(folder), os.environ.get("FPDB_ADMISSION_MYSQL_BINARY")))
            config.get_db_parameters().update(params)
        db = Database(config)
        try:
            db.recreate_tables()
            _import(db, config, tmp_path)
        finally:
            db.disconnect()

        db = Database(config)
        try:
            before = _report(db)
            assert before.transition_ledger and before.transition_details
            _assert_transition_groups(before)
            _assert_details(before)
            action, removed = _targets(before)["pressure"]
            cursor = db.get_cursor()
            statements = {
                "?": ("SELECT id, streetActionNo FROM HandsActions WHERE handId=1 AND actionNo=?",
                      "UPDATE HandsActions SET streetActionNo=? WHERE id=?"),
                "%s": ("SELECT id, streetActionNo FROM HandsActions WHERE handId=1 AND actionNo=%s",
                       "UPDATE HandsActions SET streetActionNo=%s WHERE id=%s"),
            }
            select, update = statements[db.sql.query["placeholder"]]
            cursor.execute(select, (int(action),))
            row_id, original = cursor.fetchone()
            cursor.execute(update, (int(original) + 1000, int(row_id)))
            db.commit()
        finally:
            db.disconnect()

        db = Database(config)
        try:
            changed = _report(db)
            assert list(changed.transition_ledger) == [r for r in before.transition_ledger
                if r["database_hand_id"] != 1 or r["source_action_no"] not in removed]
            _assert_transition_groups(changed)
            _assert_details(changed)
            cursor = db.get_cursor()
            cursor.execute(update, (int(original), int(row_id)))
            db.commit()
        finally:
            db.disconnect()
        db = Database(config)
        try:
            assert _report(db).as_dict() == before.as_dict()
        finally:
            db.disconnect()
