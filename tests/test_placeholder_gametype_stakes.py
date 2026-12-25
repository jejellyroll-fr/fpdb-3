"""#1311: parsers must not write placeholder sb/bb ("1"/"2") into gametype when
the hand text carries no stake information, and the DB feed must store NULL
stakes (not placeholder cents) for those hands.

Measured on the parser corpus (fresh development): exactly 21 hands reach the
placeholder writes -- all stud games with no blind posts and ``hand.sb``/``bb``
``None`` (6 Bovada cash stud, 14 Merge HORSE tournament stud, 1 iPoker
tournament stud). The PokerTracker tour-block and Merge badugi/fixTourBlinds
placeholder sites never fire for any corpus hand (instrumented measurement),
but are removed all the same: they are placeholder writers by construction.

The one-None derivation defaults (bb//2, sb*2) are deliberately KEPT: they are
the tournament level rebuild pinned by
``tests/test_pokertracker_parser_debt.py::test_short_blind_post_does_not_become_the_level``
and relied on by the #1299/#1317 stakes derivation cross-check. Only the
both-None placeholder writes are removed.

Reader guards pinned here synthetically (red on the parent head): the DB
gametype insert/lookup, ``Hand.gametypeRow()``, Merge ``fixTourBlinds``, the
PokerTracker tournament block and iPoker ``fixTourBlinds`` must not crash --
and must not invent values -- when gametype sb/bb are None.

Two reader sites were investigated and left UNCHANGED with control-flow
proofs (documented in the PR): iPoker ``_hand_big_blind`` is only called when
``gametype["bb"]`` is already truthy (the ``elif`` guarding the call is only
reached when the ``if not hand.gametype["bb"]`` branch was not taken), and the
PokerTracker "post both" comparison at readBlinds lives in the ``else`` of
``if not hand.gametype["bb"]`` -- same guarantee. Neither can see None.
"""

from __future__ import annotations

import io
import os
import re
from decimal import Decimal
from typing import Any

import pytest

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import Hand
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.iPoker.streets_actions import IPokerStreetsActionsMixin
from fpdb_3_legacy.MergeToFpdb import Merge
from fpdb_3_legacy.parser_contract import check_gametype
from tests.test_live_parser_regression import CASES

CASE_MAP = {key: (parser_class, path) for key, parser_class, path in CASES}

# The 21 corpus hands whose gametype sb/bb came from a placeholder write
# (instrumented measurement on fresh development: the only hands where any
# placeholder site fires). All are stud games: no blind posts exist, and
# hand.sb/hand.bb stay None, so the exported display carries no stakes
# parenthetical before and after the fix.
AFFECTED: dict[str, list[str]] = {
    "regression/Bovada/Stud/7-Stud-USD-2.00-4.00-201205.txt": [
        "2604291510",
        "2604291577",
        "2604291699",
        "2604291787",
    ],
    "regression/Bovada/Stud/7-StudHL-USD-0.25-0.50-201209.txt": ["2633952287"],
    "regression/Bovada/Stud/7-StudHL-USD-RING-$5-$10,$1.25Ante-201404.txt": ["2844383701"],
    "regression-tour/Merge/Mixed/HORSE-Tournament-Freeroll.201107.xml": [str(3648705012 + i) for i in range(14)],
    "regression-tour/iPoker/Stud/7-StudHi-USD-STT-5-201103.txt": ["4044858766"],
}

AFFECTED_FILES = list(AFFECTED)

GAME_LINE_TS_RE = re.compile(r" \d{4}/\d{2}/\d{2} \d{2}:\d{2}:\d{2} ET$")

# Byte-exact display pins captured on the parent head (timestamps normalized):
# the fix must not change what these hands export.
BASE_LINES: dict[tuple[str, str], str] = {
    (
        "regression/Bovada/Stud/7-Stud-USD-2.00-4.00-201205.txt",
        "2604291510",
    ): "PokerStars Game #2604291510:  7 Card Stud Limit - <TIMESTAMP>",
    (
        "regression/Bovada/Stud/7-Stud-USD-2.00-4.00-201205.txt",
        "2604291577",
    ): "PokerStars Game #2604291577:  7 Card Stud Limit - <TIMESTAMP>",
    (
        "regression/Bovada/Stud/7-Stud-USD-2.00-4.00-201205.txt",
        "2604291699",
    ): "PokerStars Game #2604291699:  7 Card Stud Limit - <TIMESTAMP>",
    (
        "regression/Bovada/Stud/7-Stud-USD-2.00-4.00-201205.txt",
        "2604291787",
    ): "PokerStars Game #2604291787:  7 Card Stud Limit - <TIMESTAMP>",
    (
        "regression/Bovada/Stud/7-StudHL-USD-0.25-0.50-201209.txt",
        "2633952287",
    ): "PokerStars Game #2633952287:  7 Card Stud Hi/Lo Limit - <TIMESTAMP>",
    (
        "regression/Bovada/Stud/7-StudHL-USD-RING-$5-$10,$1.25Ante-201404.txt",
        "2844383701",
    ): "PokerStars Game #2844383701:  7 Card Stud Hi/Lo Limit - <TIMESTAMP>",
    (
        "regression-tour/Merge/Mixed/HORSE-Tournament-Freeroll.201107.xml",
        "3648705012",
    ): "PokerStars Game #3648705012: Tournament #36447024, Freeroll Razz Limit - <TIMESTAMP>",
    (
        "regression-tour/Merge/Mixed/HORSE-Tournament-Freeroll.201107.xml",
        "3648705013",
    ): "PokerStars Game #3648705013: Tournament #36447024, Freeroll Razz Limit - <TIMESTAMP>",
    (
        "regression-tour/Merge/Mixed/HORSE-Tournament-Freeroll.201107.xml",
        "3648705014",
    ): "PokerStars Game #3648705014: Tournament #36447024, Freeroll Razz Limit - <TIMESTAMP>",
    (
        "regression-tour/Merge/Mixed/HORSE-Tournament-Freeroll.201107.xml",
        "3648705015",
    ): "PokerStars Game #3648705015: Tournament #36447024, Freeroll Razz Limit - <TIMESTAMP>",
    (
        "regression-tour/Merge/Mixed/HORSE-Tournament-Freeroll.201107.xml",
        "3648705016",
    ): "PokerStars Game #3648705016: Tournament #36447024, Freeroll 7 Card Stud Limit - <TIMESTAMP>",
    (
        "regression-tour/Merge/Mixed/HORSE-Tournament-Freeroll.201107.xml",
        "3648705017",
    ): "PokerStars Game #3648705017: Tournament #36447024, Freeroll 7 Card Stud Limit - <TIMESTAMP>",
    (
        "regression-tour/Merge/Mixed/HORSE-Tournament-Freeroll.201107.xml",
        "3648705018",
    ): "PokerStars Game #3648705018: Tournament #36447024, Freeroll 7 Card Stud Limit - <TIMESTAMP>",
    (
        "regression-tour/Merge/Mixed/HORSE-Tournament-Freeroll.201107.xml",
        "3648705019",
    ): "PokerStars Game #3648705019: Tournament #36447024, Freeroll 7 Card Stud Limit - <TIMESTAMP>",
    (
        "regression-tour/Merge/Mixed/HORSE-Tournament-Freeroll.201107.xml",
        "3648705020",
    ): "PokerStars Game #3648705020: Tournament #36447024, Freeroll 7 Card Stud Hi/Lo Limit - <TIMESTAMP>",
    (
        "regression-tour/Merge/Mixed/HORSE-Tournament-Freeroll.201107.xml",
        "3648705021",
    ): "PokerStars Game #3648705021: Tournament #36447024, Freeroll 7 Card Stud Hi/Lo Limit - <TIMESTAMP>",
    (
        "regression-tour/Merge/Mixed/HORSE-Tournament-Freeroll.201107.xml",
        "3648705022",
    ): "PokerStars Game #3648705022: Tournament #36447024, Freeroll 7 Card Stud Hi/Lo Limit - <TIMESTAMP>",
    (
        "regression-tour/Merge/Mixed/HORSE-Tournament-Freeroll.201107.xml",
        "3648705023",
    ): "PokerStars Game #3648705023: Tournament #36447024, Freeroll 7 Card Stud Hi/Lo Limit - <TIMESTAMP>",
    (
        "regression-tour/Merge/Mixed/HORSE-Tournament-Freeroll.201107.xml",
        "3648705024",
    ): "PokerStars Game #3648705024: Tournament #36447024, Freeroll 7 Card Stud Hi/Lo Limit - <TIMESTAMP>",
    (
        "regression-tour/Merge/Mixed/HORSE-Tournament-Freeroll.201107.xml",
        "3648705025",
    ): "PokerStars Game #3648705025: Tournament #36447024, Freeroll 7 Card Stud Hi/Lo Limit - <TIMESTAMP>",
    (
        "regression-tour/iPoker/Stud/7-StudHi-USD-STT-5-201103.txt",
        "4044858766",
    ): "PokerStars Game #4044858766: Tournament #699476041, 500 7 Card Stud Limit - <TIMESTAMP>",
}


def _parse(key: str, config: Config) -> dict[str, Any]:
    parser_class, path = CASE_MAP[key]
    hands = parser_class(config=config, in_path=str(path), autostart=True).getProcessedHands()
    return {str(h.handid): h for h in hands}


@pytest.fixture(scope="module")
def config() -> Config:
    return Config()


@pytest.mark.parametrize(
    ("key", "handid"),
    [(key, hid) for key, hids in AFFECTED.items() for hid in hids],
)
def test_no_placeholder_stakes_in_gametype(key: str, handid: str, config: Config) -> None:
    """The affected hands keep the sb/bb KEYS (parser_contract requires key
    presence) but the values must be None -- no invented "1"/"2".

    Red on the parent head: the placeholder writes set "1"/"2".
    """
    hand = _parse(key, config)[handid]
    assert "sb" in hand.gametype and "bb" in hand.gametype  # contract: keys present
    assert hand.gametype["sb"] is None
    assert hand.gametype["bb"] is None


@pytest.mark.parametrize(
    ("key", "handid"),
    [(key, hid) for key, hids in AFFECTED.items() for hid in hids],
)
def test_display_byte_identical_to_parent(key: str, handid: str, config: Config) -> None:
    """Preserve displayed stakes, allowing the corrected iPoker entry amount."""
    hand = _parse(key, config)[handid]
    if key == "regression-tour/iPoker/Stud/7-StudHi-USD-STT-5-201103.txt":
        assert (hand.buyin, hand.fee, hand.buyinCurrency) == (500, 50, "USD")
    buf = io.StringIO()
    hand.writeHand(buf)
    line = GAME_LINE_TS_RE.sub(" <TIMESTAMP>", buf.getvalue().splitlines()[0])
    assert line == BASE_LINES[(key, handid)]


def test_contract_accepts_none_stakes() -> None:
    """parser_contract keeps requiring the sb/bb KEYS but allows None values."""
    gametype = _full_gametype()
    violations = check_gametype(gametype)
    assert not [v for v in violations if "sb" in v.field or "bb" in v.field], violations

    # Key PRESENCE is still required: removing a stake key is a violation.
    del gametype["sb"]
    fields = {v.field for v in check_gametype(gametype)}
    assert "gametype.sb" in fields


def _make_config(db_file: str) -> Config:
    cfg = Config(file="HUD_config.test.xml" if os.path.exists("HUD_config.test.xml") else "HUD_config.xml")
    dp = cfg.get_db_parameters()
    dp.update(
        {
            "db-host": "localhost",
            "db-server": "sqlite",
            "db-port": 5432,
            "db-name": db_file,
            "db-user": "test",
            "db-password": "test",
            "db-backend": 4,
            "db-databaseName": db_file,
            "db-path": "",
        }
    )
    cfg.get_db_parameters = lambda: dp
    return cfg


def _import_files(db_file: str, recreate: bool) -> tuple[Any, tuple]:
    cfg = _make_config(db_file)
    db = Database(cfg)
    if recreate:
        db.recreate_tables()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=cfg, sql=None)
    importer.setCallHud(False)
    importer.database = db
    for key in AFFECTED_FILES:
        _parser_class, path = CASE_MAP[key]
        importer.addImportFile(str(path), "auto")
    result = importer.runImport()
    return db, result


def _affected_gametype_rows(db: Database) -> list[tuple]:
    """Gametypes rows referenced by the 21 affected hands."""
    handids = [hid for hids in AFFECTED.values() for hid in hids]
    placeholders = ",".join("?" * len(handids))
    c = db.get_cursor()
    # Only "?" placeholder marks are interpolated; the hand ids travel as
    # bound parameters, never formatted into the SQL text.
    c.execute(
        f"SELECT DISTINCT g.smallBlind, g.bigBlind, g.smallBet, g.bigBet "  # nosec B608  # nosemgrep - "?" marks
        f"FROM Hands h JOIN Gametypes g ON h.gametypeId = g.id "
        f"WHERE h.siteHandNo IN ({placeholders})",
        handids,
    )
    return c.fetchall()


def test_db_feed_stores_null_not_placeholder_cents(tmp_path: Any) -> None:
    """The DB feed must store NULL stakes (and 0 in the NOT NULL bet columns)
    for the affected hands -- not placeholder cents.

    Red on the parent head: the rows store 100/200 (smallBlind/bigBlind) and
    200/400 (smallBet/bigBet) placeholder cents.
    """
    db_file = str(tmp_path / "feed.sqlite3")
    db, (_stored, _dups, _partial, _skipped, errors, _t) = _import_files(db_file, recreate=True)
    assert errors == 0
    rows = _affected_gametype_rows(db)
    assert rows, "no gametype rows found for the affected hands"
    for small_blind, big_blind, small_bet, big_bet in rows:
        assert small_blind is None, f"smallBlind stored as {small_blind!r}, expected NULL"
        assert big_blind is None, f"bigBlind stored as {big_blind!r}, expected NULL"
        assert small_bet == 0, f"smallBet stored as {small_bet!r}, expected 0 (NOT NULL column)"
        assert big_bet == 0, f"bigBet stored as {big_bet!r}, expected 0 (NOT NULL column)"


def test_reimport_does_not_duplicate_null_stakes_gametypes(tmp_path: Any) -> None:
    """Dedup must keep working with NULL stakes: re-importing into the same
    database (hands cleared, gametypes kept) must not insert duplicate
    Gametypes rows -- the lookup query has to match NULL smallBlind/bigBlind.

    Green on the parent head too (placeholder dedup works there); it guards
    the NULL-safe lookup added by the fix.
    """
    db_file = str(tmp_path / "dedup.sqlite3")
    db, _result = _import_files(db_file, recreate=True)
    c = db.get_cursor()
    c.execute("SELECT COUNT(*) FROM Gametypes")
    before = c.fetchone()[0]
    # Clear every table that references hands (handId column or FK to Hands),
    # then Hands itself -- some child tables declare no FK in the sqlite schema.
    # Table names come from sqlite_master of this throwaway test database, so
    # the f-string SQL below interpolates test-controlled names only.
    c.execute("SELECT name FROM sqlite_master WHERE type='table'")
    tables = [row[0] for row in c.fetchall()]
    for table in tables:
        columns = [
            row[1]
            for row in c.execute(f"PRAGMA table_info({table})").fetchall()  # nosec B608  # nosemgrep - test-controlled
        ]
        fks = c.execute(f"PRAGMA foreign_key_list({table})").fetchall()  # nosec B608  # nosemgrep - test-controlled
        if "handId" in columns or any(fk[2] == "Hands" for fk in fks) or table == "Hands":
            c.execute(f"DELETE FROM {table}")  # nosec B608  # nosemgrep - test-controlled name
    db.commit()
    db.disconnect()

    db2, (_stored, _dups, _partial, _skipped, errors, _t) = _import_files(db_file, recreate=False)
    assert errors == 0
    c2 = db2.get_cursor()
    c2.execute("SELECT COUNT(*) FROM Gametypes")
    after = c2.fetchone()[0]
    assert after == before, f"Gametypes rows grew {before} -> {after} on re-import (dedup broken)"


def _bare_hand(gametype: dict[str, Any], hand_text: str = "") -> Any:
    hand = Hand.__new__(Hand)
    hand.handid = "1"
    hand.gametype = gametype
    hand.handText = hand_text
    hand.sb = None
    hand.bb = None
    return hand


def _full_gametype(**overrides: Any) -> dict[str, Any]:
    gametype = {
        "type": "ring",
        "base": "stud",
        "category": "studhi",
        "limitType": "fl",
        "currency": "USD",
        "mix": "none",
        "sb": None,
        "bb": None,
        "ante": Decimal("0.01"),
        "maxSeats": "9",
        "buyinType": "regular",
        "fast": "False",
        "newToGame": "False",
        "homeGame": "False",
        "split": "False",
    }
    gametype.update(overrides)
    return gametype


def test_db_gametype_insert_guard_synthetic(tmp_path: Any) -> None:
    """getSqlGameTypeId must not crash on None sb/bb and must store NULL.

    Red on the parent head: int(Decimal(None)) raises.
    """
    cfg = _make_config(str(tmp_path / "guard.sqlite3"))
    db = Database(cfg)
    db.recreate_tables()
    game = _full_gametype()
    gt_id = db.getSqlGameTypeId(21, game)
    assert gt_id is not None
    c = db.get_cursor()
    c.execute("SELECT smallBlind, bigBlind, smallBet, bigBet FROM Gametypes WHERE id = ?", (gt_id,))
    row = c.fetchone()
    assert row is not None
    assert row[0] is None and row[1] is None, f"expected NULL stakes, got {row}"
    assert row[2] == 0 and row[3] == 0, f"expected 0 in NOT NULL bet columns, got {row}"
    db.disconnect()


def test_gametype_row_guard_synthetic() -> None:
    """Hand.gametypeRow() must not crash on None sb/bb (prepInsert path).

    Red on the parent head: int(Decimal(None)) raises.
    """
    hand = _bare_hand(_full_gametype())
    hand.siteId = 21
    row = hand.gametypeRow()
    assert row[8] is None and row[9] is None, f"expected NULL sb/bb cents in row, got {row[8:10]}"
    assert row[10] == 0 and row[11] == 0, f"expected 0 bet columns, got {row[10:12]}"


def test_null_stakes_gametype_dedup_synthetic(tmp_path: Any) -> None:
    """getSqlGameTypeId must dedup NULL-stakes gametypes: two lookups of the
    same None-stakes game return the same id and insert exactly one row.

    Red on the parent head: int(Decimal(None)) raises before any SQL.
    """
    cfg = _make_config(str(tmp_path / "dedup-synth.sqlite3"))
    db = Database(cfg)
    db.recreate_tables()
    game = _full_gametype()
    first = db.getSqlGameTypeId(21, game)
    second = db.getSqlGameTypeId(21, game)
    assert first == second, f"NULL-stakes gametype inserted twice: ids {first} != {second}"
    c = db.get_cursor()
    c.execute("SELECT COUNT(*) FROM Gametypes")
    assert c.fetchone()[0] == 1
    # Control: a different category is a different gametype.
    other = db.getSqlGameTypeId(21, _full_gametype(category="studhilo"))
    assert other != first
    db.disconnect()


def test_ipoker_fix_tour_blinds_guard_synthetic() -> None:
    """iPoker fixTourBlinds with both stakes None must leave them None (no
    placeholder, no crash in the derivation chain or the normalization).

    Red on the parent head: the placeholder branch sets "1"/"2".
    """
    hand = _bare_hand(_full_gametype(type="tour", currency="T$"))
    IPokerStreetsActionsMixin.fixTourBlinds(None, hand)
    assert hand.gametype["sb"] is None
    assert hand.gametype["bb"] is None


def test_pokertracker_tour_block_guard_synthetic() -> None:
    """The PokerTracker tournament block must skip hands whose gametype stakes
    are both None (no placeholder, no crash in the derivation/normalization).

    Red on the parent head: the placeholder branch sets "1"/"2".
    """
    from types import SimpleNamespace

    from fpdb_3_legacy.PokerTrackerToFpdb import PokerTracker

    converter = SimpleNamespace(
        sitename="Merge",
        re_PostSB=re.compile(r"a^"),
        re_PostBB=re.compile(r"a^"),
        re_PostBoth1=re.compile(r"a^"),
        re_PostBoth2=re.compile(r"a^"),
        re_Action2=re.compile(r"a^"),
        re_Hole=re.compile(r"a^"),
        clearMoneyString=lambda s: s,
        adjustMergeTourneyStack=lambda *args: None,
        is_ipoker_skin=lambda: False,
    )
    hand = SimpleNamespace(gametype=_full_gametype(type="tour"), handText="")
    PokerTracker.readBlinds(converter, hand)
    assert hand.gametype["sb"] is None
    assert hand.gametype["bb"] is None


def test_merge_fix_tour_blinds_guard_synthetic() -> None:
    """Merge fixTourBlinds with both stakes None must leave them None (no
    placeholder, no crash in the one-None derivation chain).

    Red on the parent head: the placeholder branch sets "1"/"2".
    """
    hand = _bare_hand(_full_gametype(type="tour", secondGame="False"))
    Merge.fixTourBlinds(None, hand, {})
    assert hand.gametype["sb"] is None
    assert hand.gametype["bb"] is None
