"""The SQL predicate the legacy cash reports build from the checked stakes (#972)."""

from __future__ import annotations

import pytest

from fpdb_3_legacy.Filters import Filters
from fpdb_3_legacy.parser_contract import LIMIT_TYPES


def where(limits: list[str]) -> str:
    return Filters.get_limits_where_clause(None, limits)


@pytest.mark.parametrize("limit_type", sorted(LIMIT_TYPES))
def test_each_limit_type_selects_itself(limit_type) -> None:
    assert where([f"2{limit_type}"]) == f"AND ( (gt.limitType = '{limit_type}' and gt.bigBlind in (2)) )"


def test_cap_no_limit_is_not_cap_pot_limit() -> None:
    assert "'cp'" not in where(["2cn"])
    assert "'cn'" not in where(["2cp"])


def test_the_blinds_of_a_type_are_grouped() -> None:
    assert where(["2nl", "10nl", "2al"]) == (
        "AND ( (gt.limitType = 'nl' and gt.bigBlind in (2,10)) or (gt.limitType = 'al' and gt.bigBlind in (2)) )"
    )


def test_no_checked_stake_selects_nothing() -> None:
    assert where([]) == "AND ( gt.bigBlind in (-1) )"


def test_a_malformed_key_is_not_dropped_silently() -> None:
    with pytest.raises(ValueError, match="Not a stake key"):
        where(["2nl", "nl"])
