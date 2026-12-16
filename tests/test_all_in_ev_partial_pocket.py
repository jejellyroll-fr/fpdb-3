"""All-in EV leaves out a hand that is only partly known (#1076).

PokerStars hand #1337 is a Pot Limit Omaha all-in on the flop where plr5 shows
two of four cards. The unknown two reached the equity engine as "0x", twice,
which it rejected as a duplicate known card: the import logged an ERROR
traceback. Dealing them at random would give the equity of a random hand, not
of the cards plr5 held, so the hand gets no all-in EV, quietly.
"""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.DerivedStats import DerivedStats
from fpdb_3_legacy.Importer import Importer
from tests.helpers.analytics_golden import build_config

ROOT = Path(__file__).resolve().parents[1]
PARTIAL_SHOW_FILE = ROOT / "regression-test-files/cash/Stars/Flop/PLO-6max-USD-0.50-1.00-201204.shows.2.txt"

_ALL_IN_EV_ROWS = (
    "SELECT P.name, HP.allInEVCalculated, HP.allInEV, HP.totalProfit"
    " FROM HandsPlayers HP"
    " JOIN Hands H ON H.id = HP.handId"
    " JOIN Players P ON P.id = HP.playerId"
    " WHERE H.siteHandNo = ?"
    " ORDER BY P.name"
)


class _Records(logging.Handler):
    """Every record of one logger, whether or not that logger propagates."""

    def __init__(self) -> None:
        super().__init__(level=logging.DEBUG)
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


@pytest.fixture
def derived_stats_records():
    logger = logging.getLogger("derived_stats")
    handler = _Records()
    previous = logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)
    try:
        yield handler.records
    finally:
        logger.removeHandler(handler)
        logger.setLevel(previous)


def _stats(*players: str) -> DerivedStats:
    stats = DerivedStats()
    stats.handsplayers = {name: {"sawShowdown": True, "wentAllIn": True, "allInEV": 0} for name in players}
    return stats


def test_the_partly_shown_omaha_hand_imports_without_an_all_in_ev_error(tmp_path, derived_stats_records) -> None:
    config = build_config(tmp_path)
    db = Database(config)
    db.recreate_tables()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = db
    importer.addImportFile(str(PARTIAL_SHOW_FILE), "PokerStars")

    stored, duplicates, partial, skipped, errors, _ttime = importer.runImport()

    assert (stored, duplicates, partial, skipped, errors) == (1, 0, 0, 0, 0)
    assert [record.getMessage() for record in derived_stats_records if record.levelno >= logging.ERROR] == []
    assert any("plr5" in record.getMessage() and "2 of 4" in record.getMessage() for record in derived_stats_records)
    cursor = db.get_cursor()
    cursor.execute(_ALL_IN_EV_ROWS, (1337,))
    rows = {name: (bool(calculated), ev == profit) for name, calculated, ev, profit in cursor.fetchall()}
    # Two of plr5's four cards are unknown, so neither side's EV is known: each
    # keeps its result, as any hand without an all-in EV does.
    assert rows["plr3"] == (False, True)
    assert rows["plr5"] == (False, True)


def test_only_fully_known_pockets_are_kept() -> None:
    stats = _stats("full", "partial", "hidden", "holdem_one_card")
    holecards = {
        "full": {"hole": ["Kd", "Qc", "Jh", "9h"]},
        "partial": {"hole": ["Ah", "As", "0x", "0x"]},
        "hidden": {"hole": ["0x", "0x", "0x", "0x"]},
        "holdem_one_card": {"hole": ["Ah", "0x"]},
    }

    assert stats._all_in_pockets(list(holecards), holecards) == {"full": ["Kd", "Qc", "Jh", "9h"]}
