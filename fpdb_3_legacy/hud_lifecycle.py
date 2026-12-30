"""Ownership checks and notification framing for a GUI-owned HUD."""

from __future__ import annotations

import hmac
import re
from typing import Any

HUD_TOKEN_ENV = "FPDB_HUD_NOTIFICATION_TOKEN"  # nosec B105 - environment variable name


def owns_hud(process: Any, owner: str | None, session: str) -> bool:
    """Require the live child and its lock owner to belong to this launch."""
    if process is None or process.poll() is not None or not owner:
        return False
    fields = dict(re.findall(r"\b(pid|ppid|session|role)=([^ ]+)", owner))
    return (
        fields.get("role", "").strip("'") == "hud"
        and fields.get("session", "").strip("'") == session
        and str(process.pid) in (fields.get("pid"), fields.get("ppid"))
    )


def encode_hand(hand_id: object, token: str | None) -> str:
    return f"{token}:{hand_id}" if token else str(hand_id)


def decode_hand(message: str, token: str | None) -> str | None:
    """Reject notifications for a different HUD, including legacy messages."""
    if token:
        prefix, separator, hand = message.partition(":")
        if not separator or not hmac.compare_digest(prefix, token):
            return None
    else:
        hand = message
    return hand if hand.isascii() and hand.isdecimal() else None
