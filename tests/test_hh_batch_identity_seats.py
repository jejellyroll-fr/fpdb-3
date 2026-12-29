"""Source and converter must agree on every occupied seat before masking (#1627)."""

import pytest

from fpdb_3_legacy.hh_batch.contracts import ConvertedHand, Severity, SourceFacts
from fpdb_3_legacy.hh_batch.identity import resolve_identities

SEATS = ((1, "Alice"), (3, "Bob"), (5, "Carol"))


@pytest.mark.parametrize("converted_seats", [
    (),
    SEATS[:-1],
    (SEATS[0], SEATS[0], SEATS[2]),
    (*SEATS, SEATS[0]),
    (SEATS[0], (3, "Carol"), SEATS[2]),
])
def test_incomplete_or_duplicate_converted_seats_block_identity(converted_seats):
    facts = SourceFacts(seats=(SEATS,), names=tuple(name for _, name in SEATS))
    plan = resolve_identities([facts], [[ConvertedHand(seats=converted_seats, site="PokerStars")]])
    assert any(f.code == "identity.seat_mismatch" and f.severity is Severity.BLOCKER for f in plan.findings)
    assert not plan.aliases


def test_converted_seat_order_does_not_change_identity():
    facts = SourceFacts(seats=(SEATS,), names=tuple(name for _, name in SEATS))
    plan = resolve_identities([facts], [[ConvertedHand(seats=SEATS[::-1], site="PokerStars")]])
    assert not plan.findings
    assert set(plan.aliases) == {name for _, name in SEATS}
