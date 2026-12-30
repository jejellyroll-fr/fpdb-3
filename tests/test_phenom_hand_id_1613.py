"""The observed Phenom hand format is reversible through the legacy column."""

import pytest

from fpdb_3_legacy.phenom_hand_id import phenom_hand_id_from_legacy, phenom_hand_id_to_legacy


@pytest.mark.parametrize("token,number", [("000000000000", 0), ("0000000000ab", 171), ("ffffffffffff", 2**48 - 1)])
def test_legacy_round_trip_keeps_width(token, number):
    assert phenom_hand_id_to_legacy(token) == number
    assert phenom_hand_id_from_legacy(number) == token
    assert phenom_hand_id_from_legacy(str(number)) == token


@pytest.mark.parametrize("token", ["", "ab", "0000000000AB", "00000000000g", "0000000000000", "-1", None])
def test_rejects_other_token_formats(token):
    with pytest.raises(ValueError):
        phenom_hand_id_to_legacy(token)


@pytest.mark.parametrize("value", [-1, 2**48, True, 1.0, "1.0", "-1", "", "0xab", None])
def test_rejects_values_outside_the_legacy_contract(value):
    with pytest.raises(ValueError):
        phenom_hand_id_from_legacy(value)
