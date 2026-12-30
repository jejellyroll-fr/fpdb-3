"""Reversible conversion for Phenom's observed 12-digit lowercase hex hand IDs.

This codec does not apply to tournament UUIDs or other rooms.
"""

import re

_TOKEN = re.compile(r"[0-9a-f]{12}")
_DECIMAL = re.compile(r"[0-9]+")
_MAX_ID = (1 << 48) - 1


def phenom_hand_id_to_legacy(token: str) -> int:
    """Convert an exact source token to the existing signed BIGINT column."""
    if not isinstance(token, str) or not _TOKEN.fullmatch(token):
        raise ValueError("Invalid Phenom hand ID")
    return int(token, 16)


def phenom_hand_id_from_legacy(value: int | str) -> str:
    """Recover the fixed-width source token from an existing numeric ID."""
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ValueError("Invalid Phenom legacy hand ID")
    if isinstance(value, str) and not _DECIMAL.fullmatch(value):
        raise ValueError("Invalid Phenom legacy hand ID")
    number = int(value)
    if not 0 <= number <= _MAX_ID:
        raise ValueError("Invalid Phenom legacy hand ID")
    return f"{number:012x}"
