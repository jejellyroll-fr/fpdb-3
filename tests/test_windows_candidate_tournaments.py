"""The Windows tournament probe verifies real persisted links after restore."""

from pathlib import Path

from tools.windows_candidate_tournaments import run_tournaments

FIXTURES = Path(__file__).resolve().parents[1] / "tests/fixtures/hands/pokerstars/holdem"


def test_tournament_links_survive_two_restores(tmp_path):
    result = run_tournaments(tmp_path / "profile", FIXTURES)
    assert result["status"] == "passed"
    assert (result["tournaments"], result["tournament_players"], result["hands"]) == (2, 5, 2)
