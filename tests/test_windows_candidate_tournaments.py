"""The Windows tournament probe verifies real persisted links after restore."""

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from tools.windows_candidate_tournaments import _check_links, run_tournaments

FIXTURES = Path(__file__).resolve().parents[1] / "tests/fixtures/hands/pokerstars/holdem"


def test_tournament_links_survive_two_restores(tmp_path):
    result = run_tournaments(tmp_path / "profile", FIXTURES)
    assert result["status"] == "passed"
    assert (result["tournaments"], result["tournament_players"], result["hands"]) == (2, 5, 2)
    source = tmp_path / "profile/source.sqlite3"
    with closing(sqlite3.connect(source)) as connection:
        with connection:
            connection.execute("DELETE FROM HandsPlayers WHERE rowid IN (SELECT rowid FROM HandsPlayers LIMIT 1)")
    with pytest.raises(AssertionError, match="tournament links differ"):
        _check_links(source)
