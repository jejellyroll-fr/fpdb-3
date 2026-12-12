"""Who could steal, who did, and how the blinds answered, counted by hand (#968).

A steal is the first raise into an unopened pot from the cutoff, the button or
the small blind. The blinds then have an opportunity to fold to it or to
re-raise it, and only while the steal stands. Each column is checked for the
six players of the hand, so an opportunity that is missing, or that is given to
the wrong seat, shows up as well as a wrong outcome.
"""

from pathlib import Path

import pytest

GOLDEN = Path(__file__).resolve().parent / "fixtures" / "analytics" / "golden"

COLUMNS = (
    "stealChance",
    "stealDone",
    "success_Steal",
    "foldSbToStealChance",
    "foldBbToStealChance",
    "raiseToStealChance",
    "foldedSbToSteal",
    "foldedBbToSteal",
    "raiseToStealDone",
)
QUERY = (
    "SELECT p.name, hp.stealChance, hp.stealDone, hp.success_Steal, hp.foldSbToStealChance, "
    "hp.foldBbToStealChance, hp.raiseToStealChance, hp.foldedSbToSteal, hp.foldedBbToSteal, "
    "hp.raiseToStealDone FROM HandsPlayers hp JOIN Players p ON p.id = hp.playerId"
)

# Boris, in the cutoff, opens and the button and both blinds fold.
STOLEN = {
    "stealChance": {"Boris"},
    "stealDone": {"Boris"},
    "success_Steal": {"Boris"},
    "foldSbToStealChance": {"Dave"},
    "foldBbToStealChance": {"Erin"},
    "raiseToStealChance": {"Dave", "Erin"},
    "foldedSbToSteal": {"Dave"},
    "foldedBbToSteal": {"Erin"},
    "raiseToStealDone": set(),
}
# The same steal, re-raised by the big blind and given up by the cutoff.
RERAISED = {
    "stealChance": {"Boris"},
    "stealDone": {"Boris"},
    "success_Steal": set(),
    "foldSbToStealChance": {"Dave"},
    "foldBbToStealChance": {"Erin"},
    "raiseToStealChance": {"Dave", "Erin"},
    "foldedSbToSteal": {"Dave"},
    "foldedBbToSteal": set(),
    "raiseToStealDone": {"Erin"},
}
# Everyone folds to the small blind, who folds too: nobody opened, so nobody stole.
FOLDED_AROUND = {**dict.fromkeys(COLUMNS, set()), "stealChance": {"Boris", "Cara", "Dave"}}
# Anna opens from the hijack, which is not a steal seat: nobody is stealing.
NOT_A_STEAL: dict[str, set[str]] = dict.fromkeys(COLUMNS, set())


def _reraised_steal() -> str:
    text = (GOLDEN / "01_rfi_open.txt").read_text(encoding="utf-8")
    opened = (
        "Cara: folds\nDave: folds\nErin: folds\n"
        "Uncalled bet ($3.00) returned to Boris\nBoris collected $5.00 from pot\n"
    )
    reraised = (
        "Cara: folds\nDave: folds\nErin: raises $13.00 to $18.00\nBoris: folds\n"
        "Uncalled bet ($13.00) returned to Erin\nErin collected $11.00 from pot\n"
    )
    assert opened in text
    return text.replace(opened, reraised).replace("Total pot $5.00", "Total pot $11.00")


def _folded_to_the_big_blind() -> str:
    text = (GOLDEN / "01_rfi_open.txt").read_text(encoding="utf-8")
    opened = (
        "Boris: raises $3.00 to $5.00\nCara: folds\nDave: folds\nErin: folds\n"
        "Uncalled bet ($3.00) returned to Boris\nBoris collected $5.00 from pot\n"
    )
    folded = (
        "Boris: folds\nCara: folds\nDave: folds\nUncalled bet ($1.00) returned to Erin\nErin collected $2.00 from pot\n"
    )
    assert opened in text
    return text.replace(opened, folded).replace("Total pot $5.00", "Total pot $2.00")


EDITED = {"reraised": _reraised_steal, "folded around": _folded_to_the_big_blind}


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        ("01_rfi_open.txt", STOLEN),
        ("reraised", RERAISED),
        ("folded around", FOLDED_AROUND),
        ("04_open_3bet.txt", NOT_A_STEAL),
    ],
)
def test_each_player_s_steal_opportunity_and_answer(importer, fresh_db, tmp_path, label, expected) -> None:
    if label in EDITED:
        path = tmp_path / "edited.txt"
        path.write_text(EDITED[label](), encoding="utf-8")
    else:
        path = GOLDEN / label
    importer.addBulkImportImportFileOrDir(str(path))
    importer.runImport()
    cursor = fresh_db.get_cursor()
    cursor.execute(QUERY)
    rows = cursor.fetchall()

    assert len(rows) == 6
    seen = {column: {row[0] for row in rows if row[i]} for i, column in enumerate(COLUMNS, start=1)}
    assert seen == expected
