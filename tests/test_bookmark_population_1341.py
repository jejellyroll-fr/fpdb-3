"""Compare bookmark membership against the previous correlated predicates."""

import itertools
import re
import sqlite3
from pathlib import Path

import pytest

from fpdb_3_legacy.hand_bookmark_filters import build_bookmark_clauses
from tests.helpers.disposable_repair_sql import open_disposable_server

ROOT = Path(__file__).resolve().parents[1]

SCHEMA = """
        CREATE TABLE Gametypes (id INTEGER PRIMARY KEY, siteId INTEGER);
        CREATE TABLE Hands (id INTEGER PRIMARY KEY, gametypeId INTEGER, siteHandNo INTEGER);
        CREATE TABLE HandBookmarks (id INTEGER PRIMARY KEY, handId INTEGER UNIQUE,
                                    siteId INTEGER, siteHandNo INTEGER, reviewStatus TEXT);
        CREATE TABLE HandBookmarkTags (bookmarkId INTEGER, tagId INTEGER);
        INSERT INTO Gametypes VALUES (1, 10), (2, 20);
        INSERT INTO Hands VALUES (1, 1, 100), (2, 2, 100), (3, 1, 101),
                                 (4, 1, 102), (5, 1, 103), (6, 2, 104);
        INSERT INTO HandBookmarks VALUES (11, 1, 10, 100, 'reviewed'),
            (12, 2, 20, 100, 'unreviewed'), (13, 3, 20, 101, 'reviewed'),
            (14, 4, 10, 999, 'reviewed'), (15, 5, 10, 103, 'unreviewed'),
            (16, 99, 10, 999, 'reviewed');
        INSERT INTO HandBookmarkTags VALUES (11, 1), (11, 2), (12, 1),
            (13, 1), (14, 2), (15, 2), (16, 1);
"""


@pytest.fixture
def ledger():
    db = sqlite3.connect(":memory:")
    db.executescript(SCHEMA)
    yield db
    db.close()


@pytest.mark.parametrize("marked,review,tags,mode", tuple(itertools.product(
    ("all", "marked"), ("all", "reviewed", "unreviewed"), ((), (1,), (1, 2), (3,)), ("any", "all"),
)))
def test_live_membership_matches_correlated_reference(ledger, marked, review, tags, mode):
    clauses, params = build_bookmark_clauses(
        {"marked": marked, "review": review, "tag_ids": tags, "tag_mode": mode}, "?",
    )
    query = "SELECT h.id FROM Hands h JOIN Gametypes gt ON gt.id=h.gametypeId"
    actual = {row[0] for row in ledger.execute(  # nosemgrep  # nosec B608 - validated builder, bound values
        query + (" WHERE " + " AND ".join(clauses) if clauses else ""), params,
    )}
    bookmarks = {hand: (status, {r[0] for r in ledger.execute(
        "SELECT tagId FROM HandBookmarkTags WHERE bookmarkId=?", (bookmark,),
    )}) for bookmark, hand, status in ledger.execute("""
        SELECT b.id, h.id, b.reviewStatus FROM HandBookmarks b
        JOIN Hands h ON h.id=b.handId JOIN Gametypes g ON g.id=h.gametypeId
        WHERE b.siteId=g.siteId AND b.siteHandNo=h.siteHandNo
    """)}
    expected = set()
    for (hand,) in ledger.execute("SELECT id FROM Hands"):
        if marked == "all" and review == "all" and not tags:
            expected.add(hand)
        elif hand in bookmarks:
            status, present = bookmarks[hand]
            if review not in ("all", status):
                continue
            if tags and not (set(tags) <= present if mode == "all" else bool(set(tags) & present)):
                continue
            expected.add(hand)
    assert actual == expected


@pytest.mark.parametrize("backend", ["postgresql", "mysql84", "mariadb"])
def test_server_membership_uses_bound_values(tmp_path, backend):
    _, db = open_disposable_server(tmp_path, backend, ROOT)
    # The Database constructor initializes the application schema. Use separate
    # ordinary tables because MySQL cannot reopen a temporary table in a subquery.
    tables = ("HandBookmarkTags", "HandBookmarks", "Hands", "Gametypes")
    pattern = re.compile(r"\b(" + "|".join(tables) + r")\b")
    def fixture_tables(sql):
        return pattern.sub(lambda match: "Bench1341_" + match.group(0), sql)

    try:
        cursor = db.get_cursor()
        for statement in SCHEMA.split(";"):
            statement = statement.strip()
            if statement:
                cursor.execute(fixture_tables(statement))
        clauses, params = build_bookmark_clauses(
            {"marked": "marked", "review": "reviewed", "tag_ids": [1, 2], "tag_mode": "all"}, "%s",
        )
        # The fixture renames fixed table names and the builder binds all values.
        cursor.execute(fixture_tables("SELECT h.id FROM Hands h JOIN Gametypes gt ON gt.id=h.gametypeId WHERE "  # nosemgrep  # nosec B608
                       + " AND ".join(clauses)), params)
        assert [row[0] for row in cursor.fetchall()] == [1]
    finally:
        db.rollback()
        try:
            cursor = db.get_cursor()
            for statement in (
                "DROP TABLE IF EXISTS Bench1341_HandBookmarkTags",
                "DROP TABLE IF EXISTS Bench1341_HandBookmarks",
                "DROP TABLE IF EXISTS Bench1341_Hands",
                "DROP TABLE IF EXISTS Bench1341_Gametypes",
            ):
                cursor.execute(statement)
            db.commit()
        finally:
            db.disconnect()
