"""Stored counter versions are disclosed without modifying the database."""

import sqlite3
from contextlib import closing
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.statistical_repair import RULES, preview, stale_rules, stored_rule_statuses


def test_stored_versions_distinguish_unknown_old_new_and_invalid(tmp_path):
    path = tmp_path / "versions.sqlite"
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("CREATE TABLE AnalyticsMeta (name TEXT PRIMARY KEY, value TEXT NOT NULL)")
        names = tuple(RULES)
        connection.executemany("INSERT INTO AnalyticsMeta VALUES (?, ?)", [
            (f"statistical_rule_{names[0]}", str(RULES[names[0]].version)),
            (f"statistical_rule_{names[1]}", "0"),
            (f"statistical_rule_{names[2]}", str(RULES[names[2]].version + 1)),
            (f"statistical_rule_{names[3]}", "invalid"),
        ])
        connection.commit()
        db = SimpleNamespace(get_cursor=connection.cursor)
        before = tuple(connection.iterdump())
        statuses = stored_rule_statuses(db)
        assert [s.state for s in statuses] == ["current", "older", "newer", "invalid"]
        assert [s.recorded for s in statuses] == [1, 0, 2, None]
        assert tuple(connection.iterdump()) == before
        with closing(sqlite3.connect(path)) as reopened:
            assert stored_rule_statuses(SimpleNamespace(get_cursor=reopened.cursor)) == statuses
        connection.execute("DELETE FROM AnalyticsMeta")
        connection.commit()
        assert all(s.state == "unknown" and s.recorded is None for s in stored_rule_statuses(db))
        assert set(stale_rules(db, names)) == set(names)


def test_missing_metadata_is_unavailable_not_current():
    with closing(sqlite3.connect(":memory:")) as connection:
        with pytest.raises(sqlite3.OperationalError):
            stored_rule_statuses(SimpleNamespace(get_cursor=connection.cursor))


@pytest.mark.parametrize("value", ["-1", "+1", " 1", "1 ", "1.0", "9" * 19, "", "１"])
def test_invalid_versions_cannot_enter_a_preview(value):
    with closing(sqlite3.connect(":memory:")) as connection:
        connection.execute("CREATE TABLE AnalyticsMeta (name TEXT PRIMARY KEY, value TEXT NOT NULL)")
        connection.execute("INSERT INTO AnalyticsMeta VALUES (?, ?)", ("statistical_rule_squeeze", value))
        db = SimpleNamespace(get_cursor=connection.cursor)
        before = tuple(connection.iterdump())
        assert stored_rule_statuses(db)[0].state == "invalid"
        with pytest.raises(ValueError, match="Invalid statistical rule version"):
            stale_rules(db, ["squeeze"])
        with pytest.raises(ValueError, match="Invalid statistical rule version"):
            preview(db, ["squeeze"])
        assert tuple(connection.iterdump()) == before
