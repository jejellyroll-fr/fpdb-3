"""Conflicting public cards cannot establish Stud low potential."""

from types import SimpleNamespace

import pytest

from fpdb_3_legacy.razz_public_context import razz_public_board_at_decision, stud8_public_board_at_decision


@pytest.mark.parametrize(("variant", "project"), [("razz", razz_public_board_at_decision),
                                                  ("studhilo", stud8_public_board_at_decision)])
def test_duplicate_exposed_cards_leave_both_seats_unknown(variant, project):
    context = SimpleNamespace(variant=variant, player_id="A", street=1, opponents_able_to_respond=("B", "C"),
                              exposed_upcards=(("A", "THIRD", ("As",)), ("A", "FOURTH", ("6c",)),
                                               ("B", "THIRD", ("8d",)), ("B", "FOURTH", ("as",)),
                                               ("C", "THIRD", ("9h",)), ("C", "FOURTH", ("5s",)),
                                               ("C", "FIFTH", ("6c",))))
    board = project(context)
    assert board.ranks("A") is None and board.ranks("B") is None
    assert board.ranks("C") == (9, 5)
    assert board.unknown_players == ("A", "B")
    # A future duplicate has no effect on the earlier public prefix.
    context.exposed_upcards = tuple(item for item in context.exposed_upcards if item[:2] != ("B", "FOURTH"))
    assert project(context).ranks("A") == (1, 6)
