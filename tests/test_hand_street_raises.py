"""``Hands.street{N}Raises`` counts the bets and raises of betting round N (#968).

Round 0 is preflop (third street at stud), as in ``HandsPlayers.street{N}Raises``.
The July 2025 refactor (53dc251) started counting at the blinds and antes, which
moved every count one column up, left ``street0Raises`` at zero and dropped the
seventh street of stud. The expected values below are counted by hand in the hand
histories.
"""

from pathlib import Path

REGRESSION_FILES = Path(__file__).resolve().parents[1] / "regression-test-files" / "cash"

QUERY = "SELECT street0Raises, street1Raises, street2Raises, street3Raises, street4Raises FROM Hands"


def _raise_counts(importer, fresh_db, path: Path) -> tuple:
    importer.addBulkImportImportFileOrDir(str(path))
    importer.runImport()
    cursor = fresh_db.get_cursor()
    cursor.execute(QUERY)
    rows = cursor.fetchall()
    assert len(rows) == 1
    return tuple(rows[0])


def test_each_betting_round_of_a_holdem_hand_has_its_own_column(importer, fresh_db) -> None:
    path = REGRESSION_FILES / "Cake" / "Flop" / "LHE-FR-0.02-0.04-201105.All.streets.with.mucked.txt"

    # Preflop: one raise. Flop: bet, raise, raise. Turn: bet, raise. River: bet, raise.
    assert _raise_counts(importer, fresh_db, path) == (1, 3, 2, 2, 0)


def test_the_seventh_street_of_stud_is_counted(importer, fresh_db, tmp_path) -> None:
    source = REGRESSION_FILES / "Stars" / "Stud" / "7-Stud-USD-0.04-0.08-200911.txt"
    first_hand = source.read_text(encoding="utf-8-sig").split("\n\n\n")[0]
    path = tmp_path / source.name
    path.write_text(first_hand + "\n", encoding="utf-8")

    # Third street: only the bring-in and calls. Then one bet on each of the
    # fourth, fifth, sixth and seventh streets.
    assert _raise_counts(importer, fresh_db, path) == (0, 1, 1, 1, 1)


def test_a_stud_completion_counts_as_a_raise(importer, fresh_db) -> None:
    path = REGRESSION_FILES / "FTP" / "Stud" / "7-Stud-USD-3-6-20106.Steal.from.HJ.Failure-3bet.by.button.txt"

    # Third street: Hero completes, one raise. Fourth: bet, raise. Then one bet
    # on each of the fifth, sixth and seventh streets.
    assert _raise_counts(importer, fresh_db, path) == (2, 2, 1, 1, 1)
