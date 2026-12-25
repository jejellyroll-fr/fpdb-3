"""Contributor privacy rules: which rooms have a policy, and what it keeps (#1628).

The contributor profile is default-deny: a room without a policy here cannot be
exported for contribution, and nothing falls back to the fixture anonymizer.
"""

from __future__ import annotations

from fpdb_3_legacy.hh_batch.contracts import BatchError, RoomPolicy

#: What a policy replaces or removes: ``TransformOutput.masked`` keys.
MASKED_CATEGORIES: dict[str, str] = {
    "player_names": "Player names replaced by aliases",
    "hand_ids": "Hand numbers renumbered",
    "tournament_ids": "Tournament numbers renumbered",
    "table_ids": "Table names renumbered",
    "timestamps": "Dates moved by a whole number of weeks",
    "chat_lines": "Chat lines removed",
    "requester_details": "Lines or title text naming who requested the history removed",
    "club_names": "Home game club names replaced",
    "ticket_names": "Prize ticket names replaced",
}

#: What a policy keeps on purpose: ``TransformOutput.retained`` entries.
RETAINED_CATEGORIES: dict[str, str] = {
    "cards": "Cards dealt, discarded, shown and on the board",
    "chip_amounts": "Stacks, bets, pots and rake",
    "stakes": "Blinds, antes and blind levels",
    "buy_ins_and_prizes": "Buy-in, fee, bounty, rebuy and prize amounts",
    "game_formats": "Games, limits and table size",
    "action_sequence": "Who did what, in which order and from which seat",
    "connection_events": "Sit-out, disconnection, timeout, join and leave events",
    "finishing_positions": "Finishing places",
    "weekday_and_time_of_day": "Weekday, time of day and time between hands",
    "time_zone_labels": "Time zone written next to the dates",
    "source_timestamps": "Original dates, because no time shift was applied",
}


def policy_for(room: str) -> RoomPolicy | None:
    """A new policy for ``room``, or None when the room has no contributor rules.

    One instance serves one batch: it remembers the identifiers it scanned so
    that no replacement identifier equals one of them.
    """
    if room != "PokerStars":
        return None
    from fpdb_3_legacy.hh_batch.policy_pokerstars import PokerStarsPolicy

    return PokerStarsPolicy()


def decode_source(raw: bytes) -> str:
    """Read a source file as strict UTF-8; a byte order mark stays in the text.

    Nothing is replaced or guessed: anything else is refused.
    """
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise BatchError("privacy.unsupported_encoding") from None
    if "\x00" in text or "�" in text:
        raise BatchError("privacy.unsupported_encoding")
    return text


def encode_output(text: str) -> bytes:
    """The bytes of a rewritten file: the inverse of :func:`decode_source`."""
    return text.encode("utf-8")
