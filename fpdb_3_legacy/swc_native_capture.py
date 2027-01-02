#!/usr/bin/env python3
"""Decode what the SwC tap captured from the native client.

The tap itself -- building it, loading it into the client and the command that
launches SwC with it -- is in :mod:`fpdb_3_legacy.capture.swc_client`, apart
from fpdb's core (#451). This module only reads the archive the tap writes.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
import struct
import threading
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, BinaryIO

from fpdb_3_legacy.http_capture_diff import diff_snapshot_steps
from fpdb_3_legacy.http_capture_models import swc_game_definition_by_name
from fpdb_3_legacy.loggingFpdb import get_logger
from fpdb_3_legacy.swc_http_adapter import card_id_to_str

log = get_logger("swc_native_capture")

#: Where the SwC tap writes what it captured: ``capture.swc_tap_build`` builds the
#: tap into the same folder, and this module only ever reads from it.
BUILD_DIR = Path.home() / ".fpdb" / "swc-native-capture"

DEFAULT_ARCHIVE = BUILD_DIR / "swc-native.raw"
DEFAULT_STATUS = BUILD_DIR / "swc-native.status"

_HEADER = struct.Struct("=IHBBHHIQ")
_MAGIC = 0x53574354
_VERSION = 1
_MAX_PAYLOAD = 16 * 1024 * 1024

#: The largest frame a bare four-byte record is allowed to announce when it is
#: being used to prove alignment. Deliberately far below _MAX_PAYLOAD, which
#: bounds what the archive format will carry rather than what this protocol
#: sends: across 12 026 captured records the largest message was 179 328 bytes
#: and the 99th percentile 6 907. A record joined mid-payload decodes to an
#: arbitrary 32-bit number, so the narrower the window the less often one of
#: those can pass for a length -- 16 MiB accepts 0.39% of them, 1 MiB 0.024%,
#: and 1 MiB still leaves almost six times the largest message ever seen.
_MAX_ANCHOR_PAYLOAD = 1024 * 1024


@dataclass(frozen=True)
class NativeCaptureRecord:
    captured_at: datetime
    direction: str
    peer_port: int
    payload: bytes
    connection_id: int = 0
    #: Which injected client wrote this record. Several clients append to one
    #: archive, so the socket alone does not identify a stream: two processes
    #: routinely hold the same small socket number.
    source_id: int = 0


@dataclass(frozen=True)
class NativeProtocolMessage:
    captured_at: datetime
    payload: bytes
    peer_port: int = 0
    connection_id: int = 0
    direction: str = "received"
    source_id: int = 0


@dataclass(frozen=True)
class NativeDealerMessage:
    timestamp: str
    text: str
    table_id: int | None = None
    peer_port: int = 0


@dataclass(frozen=True)
class NativeHandSummary:
    table_id: int
    hand_id: int
    table_name: str | None
    snapshot_count: int
    family: str = "unknown"
    tournament_id: int | None = None
    rounds: tuple[int, ...] = ()
    players: tuple[str, ...] = ()


@dataclass(frozen=True)
class NativeTableInfo:
    table_id: int
    name: str
    tournament_id: int | None
    family: str
    #: The room's seat capacity, when the descriptor's trailer carried it.
    max_seats: int | None = None
    #: The betting limit the descriptor's game signature names (``fl``/``pl``/``nl``).
    limit_type: str | None = None


@dataclass(frozen=True)
class NativePlayerIdentity:
    player_id: int
    name: str
    stack_units: int | None = None
    is_active: bool = False
    native_status: int | None = None
    #: The physical seat this record occupies in the snapshot's seat array, the
    #: same index the type-9 actions carry. None when the seat walk failed.
    seat_idx: int | None = None
    #: The seat's state block (flags, funds, cards), which precedes the record.
    state_block: bytes = b""


@dataclass(frozen=True)
class NativeStackTransition:
    table_id: int
    hand_id: int
    round_number: int
    player_id: int
    player_name: str
    previous_stack: int
    current_stack: int

    @property
    def delta(self) -> int:
        return self.current_stack - self.previous_stack


@dataclass(frozen=True)
class NativeSeatEvidence:
    table_id: int
    hand_id: int
    seat_idx: int
    player_id: int
    player_name: str
    source: str = "unique_raw_funds_decrease"


@dataclass(frozen=True)
class NativeCollectionEvent:
    table_id: int
    hand_id: int
    player_index: int
    player_name: str
    amount_native: int
    amount_displayed: str
    money_type: str
    native_units_per_display_unit: int | None
    text: str


@dataclass(frozen=True)
class NativeAnimationEvent:
    table_id: int
    hand_id: int
    round_number: int
    event_index: int
    type_code: int
    action_code: int
    funds: int
    seat_idx: int
    raw_payload: bytes
    table_message: str | None = None
    card_mnemonic: str | None = None


@dataclass(frozen=True)
class NativeGameStateSnapshot:
    """Confirmed identifiers from a native CClientGameState message.

    ``raw_payload`` deliberately remains available while the variable player
    records and animation-event suffix are still being decoded.
    """

    captured_at: datetime
    table_id: int
    hand_id: int
    round_number: int
    players: tuple[NativePlayerIdentity, ...]
    raw_payload: bytes
    peer_port: int = 0


_ROUND_STREETS = {
    "holdem": {0: "BLINDSANTES", 1: "PREFLOP", 2: "FLOP", 3: "TURN", 4: "RIVER", 5: "SHOWDOWN", 6: "SETTLEMENT"},
    "omaha": {0: "BLINDSANTES", 1: "PREFLOP", 2: "FLOP", 3: "TURN", 4: "RIVER", 5: "SHOWDOWN", 6: "SETTLEMENT"},
    "drawmaha": {
        0: "BLINDSANTES",
        1: "DEAL",
        2: "DRAWONE",
        3: "DRAWTWO",
        4: "DRAWTHREE",
        6: "SHOWDOWN",
        7: "SETTLEMENT",
    },
    "ofc": {0: "DEAL", 1: "ROUND1", 2: "ROUND2", 3: "ROUND3", 4: "ROUND4", 5: "SHOWDOWN", 6: "SETTLEMENT"},
}

_STREET_PROFILES = {
    "holdem": ["BLINDSANTES", "PREFLOP", "FLOP", "TURN", "RIVER"],
    "omaha": ["BLINDSANTES", "PREFLOP", "FLOP", "TURN", "RIVER"],
    "draw": ["BLINDSANTES", "DEAL", "DRAWONE"],
    "drawmaha": ["BLINDSANTES", "DEAL", "DRAWONE", "DRAWTWO", "DRAWTHREE"],
    "ofc": ["DEAL", "ROUND1", "ROUND2", "ROUND3", "ROUND4"],
}

# Once the exact game is known (mixed-game tables), streets are resolved per FPDB
# category rather than per family. Round->street maps below are anchored on the
# observed native round span and, for draw games, on the dealer-announced draw
# rounds (2/4/6); settlement is the last round and showdown the one before it.
_STUD_ROUND_STREETS = {
    0: "BLINDSANTES",
    1: "THIRD",
    2: "FOURTH",
    3: "FIFTH",
    4: "SIXTH",
    5: "SEVENTH",
    6: "SHOWDOWN",
    7: "SETTLEMENT",
}
_SINGLE_DRAW_ROUND_STREETS = {
    0: "BLINDSANTES",
    1: "DEAL",
    2: "DRAWONE",
    3: "DRAWONE",
    4: "DRAWONE",
    5: "SHOWDOWN",
    6: "SETTLEMENT",
}
_TRIPLE_DRAW_ROUND_STREETS = {
    0: "BLINDSANTES",
    1: "DEAL",
    2: "DRAWONE",
    3: "DRAWONE",
    4: "DRAWTWO",
    5: "DRAWTWO",
    6: "DRAWTHREE",
    7: "DRAWTHREE",
    8: "SHOWDOWN",
    9: "SETTLEMENT",
}
_STUD_STREETS = ["BLINDSANTES", "THIRD", "FOURTH", "FIFTH", "SIXTH", "SEVENTH"]
_SINGLE_DRAW_STREETS = ["BLINDSANTES", "DEAL", "DRAWONE"]
_TRIPLE_DRAW_STREETS = ["BLINDSANTES", "DEAL", "DRAWONE", "DRAWTWO", "DRAWTHREE"]

_SINGLE_NATIVE_DRAW_CATEGORIES = frozenset({"27_1draw", "fivedraw"})
_NATIVE_DRAW_CATEGORIES = _SINGLE_NATIVE_DRAW_CATEGORIES | {"27_3draw", "badugi", "badeucey", "badacey"}
_DRAW_STREETS = ("DRAWONE", "DRAWTWO", "DRAWTHREE")


def _native_draw_street(category: str, round_number: int) -> str:
    """Even draw rounds can still carry the preceding betting action."""
    rounds = _SINGLE_DRAW_ROUND_STREETS if category in _SINGLE_NATIVE_DRAW_CATEGORIES else _TRIPLE_DRAW_ROUND_STREETS
    showdown_round = 4 if category in _SINGLE_NATIVE_DRAW_CATEGORIES else 8
    if round_number in range(2, showdown_round + 1, 2):
        return "DEAL" if round_number == 2 else _DRAW_STREETS[(round_number - 4) // 2]
    return rounds.get(round_number, "UNKNOWN")


_CATEGORY_ROUND_STREETS = {
    "fivedraw": _SINGLE_DRAW_ROUND_STREETS,
    "studhi": _STUD_ROUND_STREETS,
    "studhilo": _STUD_ROUND_STREETS,
    "razz": _STUD_ROUND_STREETS,
    "27_1draw": _SINGLE_DRAW_ROUND_STREETS,
    "27_3draw": _TRIPLE_DRAW_ROUND_STREETS,
    "badugi": _TRIPLE_DRAW_ROUND_STREETS,
    "badeucey": _TRIPLE_DRAW_ROUND_STREETS,
    "badacey": _TRIPLE_DRAW_ROUND_STREETS,
}
_CATEGORY_STREET_PROFILES = {
    "fivedraw": _SINGLE_DRAW_STREETS,
    "studhi": _STUD_STREETS,
    "studhilo": _STUD_STREETS,
    "razz": _STUD_STREETS,
    "27_1draw": _SINGLE_DRAW_STREETS,
    "27_3draw": _TRIPLE_DRAW_STREETS,
    "badugi": _TRIPLE_DRAW_STREETS,
    "badeucey": _TRIPLE_DRAW_STREETS,
    "badacey": _TRIPLE_DRAW_STREETS,
}


def _native_round_street_map(family: str, category: str) -> dict[int, str]:
    return _CATEGORY_ROUND_STREETS.get(category) or _ROUND_STREETS.get(family, {})


def _native_street_profile(family: str, category: str) -> list[str]:
    return _CATEGORY_STREET_PROFILES.get(category) or _STREET_PROFILES.get(family, [])


def _native_family_gametype(family: str) -> tuple[str, str, str]:
    return {
        "holdem": ("hold", "holdem", "nl"),
        "omaha": ("hold", "omahahi", "pl"),
        "draw": ("draw", "27_1draw", "nl"),
        "drawmaha": ("draw", "drawmaha", "unknown"),
        "ofc": ("ofc", "ofc", "unknown"),
    }.get(family, ("unknown", "unknown", "unknown"))


def native_action_street(
    family: str,
    round_number: int,
    event_types: tuple[int, ...],
    category: str = "",
    *,
    event_index: int | None = None,
    transition_indexes: tuple[int, ...] = (),
) -> str:
    """Place an action on its street, resolving per category when known.

    The round-before-board-reveal shift only applies to community-card games
    (Hold'em/Omaha/Drawmaha), where a type-2 board animation rides on the
    pre-transition snapshot. Stud snapshots can likewise contain the closing
    action before later deal/transition events; native round 6 actions are the
    seventh-street betting round, not showdown actions.
    """
    if category in _NATIVE_DRAW_CATEGORIES:
        return _native_draw_street(category, round_number)
    board_game = family in {"holdem", "omaha", "drawmaha"}
    board_transition = (round_number in {2, 3, 4} and 2 in event_types) or (round_number == 5 and 3 in event_types)
    action_round = round_number - 1 if board_game and board_transition else round_number
    stud_transition_after_action = (
        family == "stud"
        and event_index is not None
        and round_number in {2, 3, 4, 5}
        and any(index > event_index for index in transition_indexes)
    )
    if stud_transition_after_action or (family == "stud" and round_number == 6):
        action_round = round_number - 1
    return _native_round_street_map(family, category).get(action_round, "UNKNOWN")


class NativeProtocolDecoder:
    """Reassemble SwC's uint32-le length-prefixed messages across SSL reads."""

    #: How long a half-written message may wait for its remainder before the
    #: buffer holding it is treated as belonging to a connection that is gone.
    #: The two halves of a message share a timestamp in practice, and a tailer's
    #: poll is 2.5s, so this only ever fires on a real discontinuity -- a client
    #: that reconnected onto the same socket number, whose correctly framed bytes
    #: would otherwise be swallowed as the end of the previous connection's frame.
    STALE_PARTIAL_SECONDS = 30.0

    def __init__(self, direction: str = "received", *, resynchronize: bool = False) -> None:
        self.buffer = bytearray()
        self.message_timestamp: datetime | None = None
        self.direction = direction
        #: Whether an unreadable length discards the buffer and realigns instead
        #: of raising. A live tap needs this; reading a finished archive does not
        #: (there, an unreadable length is a fact worth surfacing).
        self.resynchronize = resynchronize
        #: Whether the next byte is known to start a message. A tap injected into
        #: a client that already holds a connection joins mid-message, so it must
        #: prove alignment before decoding anything (see _anchors_a_message).
        self.aligned = not resynchronize
        self.discarded_bytes = 0
        #: When the most recent record of this stream arrived, so a half-message
        #: left behind by a connection that is gone can be recognised as stale.
        self.last_record_at: datetime | None = None

    def _partial_is_stale(self, now: datetime) -> bool:
        """Whether the buffered half-message is too old to still be completed."""
        last = self.last_record_at
        if last is None:
            return False
        return (now - last).total_seconds() > self.STALE_PARTIAL_SECONDS

    @staticmethod
    def _anchors_a_message(payload: bytes) -> bool:
        """Whether this record self-evidently begins a message.

        Guessing alignment from "the length looks plausible" is not enough: a
        payload joined mid-message can start with bytes that read as a perfectly
        ordinary length -- a class-22 body beginning ``16 00 07 00`` announces a
        458,774-byte frame -- and the decoder would then swallow every correctly
        framed record after it as filler, losing hands silently rather than
        loudly. Only two shapes prove alignment on their own:

        * a record that is exactly a length (SwC sends the 4-byte length in an
          SSL_read of its own -- half the records in a capture are these), or
        * a record holding exactly one whole message.

        The four-byte shape cannot be given up even though it is the weaker of
        the two: the tap records returned bytes and cannot tell a length prefix
        from a four-byte tail of a payload, but in 12 026 captured records
        *nothing* held a whole message (5 861 four-byte records, 5 860 messages),
        so dropping it would leave a live stream with no way to align at all --
        not even on a fresh connection, which starts unaligned too. What can be
        done is to narrow the window a stray four bytes could pass through, hence
        the tighter bound on what a bare length may announce.
        """
        if len(payload) < 4:
            return False
        size = int.from_bytes(payload[:4], "little")
        if len(payload) == 4:
            return 0 < size <= _MAX_ANCHOR_PAYLOAD
        return 0 < size <= _MAX_PAYLOAD and len(payload) == 4 + size

    def feed(self, record: NativeCaptureRecord) -> list[NativeProtocolMessage]:
        if record.direction != self.direction:
            return []
        if self.resynchronize and self.buffer and self._partial_is_stale(record.captured_at):
            # Whatever this half-message belonged to is not coming back. Drop it
            # and make the next records prove alignment, rather than letting a new
            # connection's bytes complete the previous one's frame.
            self.discarded_bytes += len(self.buffer)
            self.buffer.clear()
            self.message_timestamp = None
            self.aligned = False
        if not self.aligned:
            if not self._anchors_a_message(record.payload):
                # Cannot be framed and cannot be trusted: drop it and look at the
                # next record. SwC starts a message often enough that alignment
                # returns within a message or two.
                self.discarded_bytes += len(record.payload)
                return []
            self.aligned = True
        if not self.buffer:
            self.message_timestamp = record.captured_at
        self.buffer.extend(record.payload)
        self.last_record_at = record.captured_at
        messages = []
        while len(self.buffer) >= 4:
            size = int.from_bytes(self.buffer[:4], "little")
            if size > _MAX_PAYLOAD:
                if not self.resynchronize:
                    raise ValueError("SwC native protocol message is too large")
                # Injecting into a client that already holds a TLS connection
                # lands mid-message: the SSL_read in flight when the hook went in
                # returned through the unpatched function, so the first bytes we
                # see are a payload with no length in front of them. Those bytes
                # can never be framed, and keeping them would make every later
                # poll re-raise on the same buffer -- the stream would be lost for
                # good. Drop them and let the next record start a frame; SwC
                # sends the length in a read of its own, so alignment is regained
                # almost immediately.
                self.discarded_bytes += len(self.buffer)
                self.buffer.clear()
                self.message_timestamp = None
                # Alignment is lost again, so the next records have to prove it.
                self.aligned = False
                break
            if len(self.buffer) < 4 + size:
                break
            payload = bytes(self.buffer[4 : 4 + size])
            del self.buffer[: 4 + size]
            messages.append(
                NativeProtocolMessage(
                    captured_at=self.message_timestamp or record.captured_at,
                    payload=payload,
                    peer_port=record.peer_port,
                    connection_id=record.connection_id,
                    direction=record.direction,
                    source_id=record.source_id,
                )
            )
            self.message_timestamp = record.captured_at if self.buffer else None
        return messages

    def finish(self) -> None:
        if self.buffer:
            raise ValueError("truncated SwC native protocol message")


class NativeProtocolStream:
    """Reassemble protocol messages from records that arrive a batch at a time.

    ``iter_protocol_messages`` is for a complete archive: it builds decoders,
    drains them, and ``finish()``es them -- which raises when a message is only
    half written. A tailer never reads a complete archive. It reads whatever
    landed since the last poll, and a length-prefixed message routinely spans two
    polls, because SwC sends the 4-byte length in an SSL_read of its own (the
    archive is full of 4-byte records followed by their payload).

    Rebuilding the decoders every batch therefore raised on that dangling prefix
    and threw it away, and since the read offset had already advanced those bytes
    never came back: the next batch read the continuation as a length field and
    the stream desynchronised for good. Keeping the decoders here is what lets a
    message be completed by the batch that carries its second half.
    """

    def __init__(self, *, include_outbound: bool = False) -> None:
        self._decoders: dict[tuple[int, int, int, str], NativeProtocolDecoder] = {}
        self._include_outbound = include_outbound

    def feed(self, records: Iterable[NativeCaptureRecord]) -> list[NativeProtocolMessage]:
        """Every message completed by these records; partial ones stay buffered."""
        messages: list[NativeProtocolMessage] = []
        for record in records:
            if record.direction == "sent" and not self._include_outbound:
                continue
            key = (record.source_id, record.peer_port, record.connection_id, record.direction)
            decoder = self._decoders.get(key)
            if decoder is None:
                decoder = NativeProtocolDecoder(record.direction, resynchronize=True)
                self._decoders[key] = decoder
            before = decoder.discarded_bytes
            messages.extend(decoder.feed(record))
            if decoder.discarded_bytes != before:
                log.info(
                    "SwC stream %s realigned after %d unframed byte(s); this is expected once "
                    "when the tap attaches to a connection that was already open",
                    key,
                    decoder.discarded_bytes - before,
                )
        return messages


def iter_protocol_messages(
    records: Iterator[NativeCaptureRecord], *, include_outbound: bool = False
) -> Iterator[NativeProtocolMessage]:
    # Keyed by the whole stream identity: two clients sharing one archive can
    # hold the same peer port and the same socket number, and splicing their
    # plaintext into one buffer produces invalid message lengths and lost hands.
    decoders: dict[tuple[int, int, int, str], NativeProtocolDecoder] = {}
    for record in records:
        if record.direction == "sent" and not include_outbound:
            continue
        key = (record.source_id, record.peer_port, record.connection_id, record.direction)
        decoder = decoders.setdefault(key, NativeProtocolDecoder(record.direction))
        yield from decoder.feed(record)
    for decoder in decoders.values():
        decoder.finish()


def extract_native_outbound_login_name(message: NativeProtocolMessage) -> str | None:
    """Read only the username from an outbound login message, never credentials."""
    payload = message.payload
    if message.direction != "sent" or len(payload) < 8 or int.from_bytes(payload[:2], "little") != 4:
        return None
    name_size = int.from_bytes(payload[6:8], "little")
    if not 1 <= name_size <= 32 or 8 + name_size > len(payload):
        return None
    try:
        name = payload[8 : 8 + name_size].decode("utf-8")
    except UnicodeDecodeError:
        return None
    return name if name.isprintable() and not any(character.isspace() for character in name) else None


def parse_native_outbound_action(message: NativeProtocolMessage) -> dict | None:
    """Decode the fixed-width client action command while preserving its opaque argument."""
    payload = message.payload
    if (
        message.direction != "sent"
        or len(payload) != 18
        or int.from_bytes(payload[:2], "little") != 307
        or payload[12:] != b"\0" * 6
        or payload[10] not in _NATIVE_ACTION_LABELS
    ):
        return None
    return {
        "timestamp": message.captured_at.isoformat(),
        "table_id": int.from_bytes(payload[6:10], "little"),
        "action_code": payload[10],
        "action": _NATIVE_ACTION_LABELS[payload[10]],
        "native_argument": payload[11],
        "raw_hex": payload.hex(),
        "source": "swc_native_outbound_type_307",
    }


def parse_native_outbound_seat_request(message: NativeProtocolMessage) -> dict | None:
    """Decode the table, seat and requested stack from an outbound type-11 join."""
    payload = message.payload
    if message.direction != "sent" or len(payload) != 43 or int.from_bytes(payload[:2], "little") != 11:
        return None
    table_id = int.from_bytes(payload[6:10], "little")
    seat_idx = int.from_bytes(payload[10:14], "little")
    requested_stack = int.from_bytes(payload[14:18], "little")
    if table_id == 0 or seat_idx > 9 or requested_stack == 0:
        return None
    return {
        "timestamp": message.captured_at.isoformat(),
        "table_id": table_id,
        "seat_idx": seat_idx,
        "requested_stack_native": requested_stack,
        "source": "swc_native_outbound_type_11_seat_request",
    }


def extract_native_table_player_stacks(message: NativeProtocolMessage) -> dict | None:  # noqa: C901
    """Decode the exact player stacks from a received type-23 table roster."""
    payload = message.payload
    if message.direction != "received" or len(payload) < 24 or int.from_bytes(payload[:2], "little") != 23:
        return None
    table_id = int.from_bytes(payload[10:14], "little")
    expected_count = int.from_bytes(payload[14:16], "little")
    if table_id == 0 or not 1 <= expected_count <= 10:
        return None
    players = []
    cursor = 16
    for _ in range(expected_count):
        if cursor + 6 > len(payload):
            return None
        player_id = int.from_bytes(payload[cursor : cursor + 4], "little")
        name_size = int.from_bytes(payload[cursor + 4 : cursor + 6], "little")
        name_start = cursor + 6
        name_end = name_start + name_size
        if not 2 <= name_size <= 32 or name_end + 5 > len(payload):
            return None
        try:
            name = payload[name_start:name_end].decode("utf-8")
        except UnicodeDecodeError:
            return None
        # A native amount like every other (decode_native_amount): read as
        # three plain bytes, a 4.00 stack was 31.52.
        stack = decode_native_amount(payload, name_end + 2)
        if payload[name_end : name_end + 2] != b"\0\0" or not name.isprintable() or stack is None:
            return None
        players.append({"player_id": player_id, "name": name, "starting_stack": stack[0]})
        next_name = None
        for offset in range(name_end + 5, len(payload) - 5):
            candidate_size = int.from_bytes(payload[offset + 4 : offset + 6], "little")
            if not 2 <= candidate_size <= 32 or offset + 6 + candidate_size + 5 > len(payload):
                continue
            candidate_end = offset + 6 + candidate_size
            if payload[candidate_end : candidate_end + 2] != b"\0\0":
                continue
            try:
                candidate = payload[offset + 6 : candidate_end].decode("utf-8")
            except UnicodeDecodeError:
                continue
            if candidate.isprintable() and not any(character.isspace() for character in candidate):
                next_name = offset
                break
        cursor = next_name if next_name is not None else len(payload)
    return {
        "timestamp": message.captured_at.isoformat(),
        "table_id": table_id,
        "players": players,
        "source": "swc_native_received_type_23_table_roster",
    }


def _collect_native_outbound_actions(messages: list[NativeProtocolMessage]) -> dict[tuple[int, int], list[dict]]:
    login_names = {name for message in messages if (name := extract_native_outbound_login_name(message)) is not None}
    local_player = next(iter(login_names)) if len(login_names) == 1 else None
    result: dict[tuple[int, int], list[dict]] = {}
    table_ids = {
        action["table_id"] for message in messages if (action := parse_native_outbound_action(message)) is not None
    }
    for index, message in enumerate(messages):
        action = parse_native_outbound_action(message)
        if action is None:
            continue
        for following in messages[index + 1 :]:
            delay = (following.captured_at - message.captured_at).total_seconds()
            if delay > 2:
                break
            snapshot = extract_game_state(following, table_ids)
            if snapshot is None or snapshot.table_id != action["table_id"]:
                continue
            matching = [
                event
                for event in extract_native_animation_events(following, table_ids)
                if event.type_code == 9 and event.action_code == action["action_code"]
            ]
            if len(matching) != 1:
                continue
            action.update(
                hand_id=snapshot.hand_id,
                native_round=snapshot.round_number,
                server_native_index=matching[0].seat_idx,
                server_funds_byte=matching[0].funds,
                round_trip_ms=round(delay * 1000),
                player=local_player,
            )
            result.setdefault((snapshot.table_id, snapshot.hand_id), []).append(action)
            break
    return result


_PRINTABLE = re.compile(rb"[\x20-\x7e]{4,}")
_TIMESTAMP = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")
_TAG = re.compile(r"<[^>]+>")
# An all-in splits the payout per pot: "alice wins side pot 1(600) with ..." and
# "alice wins main pot(4,123) with ...", one line each.
_DEALER_WIN_TEXT = re.compile(r"^(?P<name>.+?) wins (?:main pot|side pot \d+)?\s?\((?P<amount>[\d,.]+)\)(?:\s|:|$)")
_DEALER_RETURN_TEXT = re.compile(r"^Uncalled bet \((?P<amount>[\d,.]+)\) returned to (?P<name>.+)$")
_DEALER_DRAW_TEXT = re.compile(
    r"^(?P<ordinal>First|Second|Final) draw: (?P<name>.+?) (?:draws (?P<count>\d+)|stands pat)$"
)
_OFC_HAND_RESULT = re.compile(r"^Hand #(?P<number>\d+) finished - (?P<scores>.+)$")
_OFC_TOTAL_RESULT = re.compile(r"^TOTAL - (?P<scores>.+)$")
_OFC_PAYOUT = re.compile(r"^(?P<name>.+?) wins (?P<amount>\d+\.\d{2})$")
_OFC_FANTASY_LAND = re.compile(r"^(?P<name>.+?) is in fantasy land\. The button will not be moved$")
_OFC_GAME_COMPLETE = re.compile(r"^Game complete, (?P<hands>\d+) hands played$")
_OFC_GAME_START = re.compile(r"^New game started \((?P<hands>\d+) hands\)$")
_NATIVE_WIN_TEXT = re.compile(
    r'<nick s="(?P<seat>\d+)">(?P<name>[^<]+)</nick> wins.*?'
    r'<money a="(?P<amount>\d+)" mt="(?P<money_type>[^"]+)">(?P<displayed>[0-9.]+)</money>',
    re.DOTALL,
)
#: Events that are only type, action, amount and seat: four bytes, or six when
#: the amount takes its three-byte form -- an ante or a bring-in of 32 or more,
#: whose chips (type 4) used to make the whole list unreadable.
_SHORT_ANIMATION_EVENTS = frozenset({1, 2, 3, 4, 6, 25})
#: Events that carry a label after the seat: type, action, amount, seat,
#: a length-prefixed label, then six bytes. The label is usually empty -- which
#: is why these looked like fixed 12- and 14-byte records -- but an action the
#: room takes for a player who timed out is labelled ``TO``, and an uncalled bet
#: ``UB``; read at a fixed length, either threw out the whole event list, and
#: with it the actions next to it (a timed-out bring-in left its hand 5 short).
_LABELLED_ANIMATION_EVENTS = frozenset({7, 9, 12})
_LABELLED_ANIMATION_EVENT_TAIL = 6
_NATIVE_ACTION_LABELS = {
    1: "fold",
    2: "check",
    3: "call",
    4: "ante",
    5: "bring_in",
    6: "small_blind",
    7: "big_blind",
    8: "bet",
    9: "raise",
}
_NATIVE_CARD_MNEMONIC = re.compile(r"^D\.(?P<cards>\d+(?:;\d+)*)\.O\.[A-Z]+$")


def parse_native_card_mnemonic(value: str) -> tuple[str, ...]:
    """Decode an observed SwC evaluated-card mnemonic."""
    match = _NATIVE_CARD_MNEMONIC.fullmatch(value)
    if match is None:
        return ()
    card_ids = [int(card_id) for card_id in match.group("cards").split(";")]
    if any(card_id < 0 or card_id > 51 for card_id in card_ids):
        return ()
    return tuple(card_id_to_str(card_id) for card_id in card_ids)


# OFC settlement snapshots reveal each shown board as evaluated rows shaped
# ``<X>.<card;ids>.<Y>.<Z>``, e.g. ``H.42;19;16;14;13.M.H``. The prefix/suffix
# letters vary across hands and are not interpreted; only the card ids and the
# row size (3 = top row, 5 = middle/bottom) are decoded. Grouping rows into
# per-player top/middle/bottom boards is deliberately not attempted: the token
# order does not reliably match player identity (a captured example produces
# fouled boards and mismatched dealer descriptions when grouped sequentially).
_NATIVE_OFC_SHOWDOWN_ROW = re.compile(rb"[A-Z]\.((?:\d{1,2};){2,4}\d{1,2})\.[A-Z]\.[A-Z]")
_OFC_ROW_SIZES = (3, 5)


def parse_native_ofc_showdown_row(card_ids: str) -> tuple[str, ...]:
    """Decode one OFC settlement row's ``;``-separated card ids into cards.

    Returns ``()`` unless the row has a valid OFC size (3 or 5), every id is a
    distinct card in ``0..51``.
    """
    ids = [int(card_id) for card_id in card_ids.split(";")]
    if len(ids) not in _OFC_ROW_SIZES:
        return ()
    if any(card_id < 0 or card_id > 51 for card_id in ids):
        return ()
    if len(set(ids)) != len(ids):
        return ()
    return tuple(card_id_to_str(card_id) for card_id in ids)


def extract_native_ofc_showdown_rows(snapshots: list[NativeGameStateSnapshot]) -> list[dict]:
    """Return the evaluated OFC rows revealed at settlement, as capture evidence.

    Reads the snapshot that exposes the most rows (the completed settlement view)
    and decodes each row's cards in payload order. A three-card row is labelled
    ``top`` (an OFC top row is always three cards); five-card rows are left
    ``row: null`` because middle and bottom cannot be told apart without proven
    player attribution. Returns ``[]`` when nothing decodes cleanly or the same
    card appears twice (a sign of a false-positive match).
    """
    best: list[tuple[str, ...]] = []
    for snapshot in snapshots:
        rows: list[tuple[str, ...]] = []
        for match in _NATIVE_OFC_SHOWDOWN_ROW.finditer(snapshot.raw_payload):
            cards = parse_native_ofc_showdown_row(match.group(1).decode())
            if cards:
                rows.append(cards)
        if len(rows) > len(best):
            best = rows

    all_cards = [card for row in best for card in row]
    if len(set(all_cards)) != len(all_cards):
        return []
    return [{"cards": list(row), "card_count": len(row), "row": "top" if len(row) == 3 else None} for row in best]


#: A seat state block holds the seat's cards after the funds and the street bet
#: (both native amounts) and six further bytes: ``<count> <slot>...``.
_NATIVE_SEAT_BYTES_BEFORE_CARDS = 6
_NATIVE_HIDDEN_CARD = 0xFF
#: Stud slots: two down cards, the door card and fourth to sixth street face up,
#: then the seventh-street down card.
_STUD_UPCARD_STREETS = ("THIRD", "FOURTH", "FIFTH", "SIXTH")
_STUD_SEVENTH_SLOT = 6
_STUD_DOWN_SLOTS = (0, 1, _STUD_SEVENTH_SLOT)
_STUD_BETTING_STREETS = frozenset({"THIRD", "FOURTH", "FIFTH", "SIXTH", "SEVENTH"})


def native_seat_cards(state_block: bytes) -> bytes | None:
    """The card slots of one seat state block (0xFF hidden), or None if it does not parse.

    The block reads, after its flags: funds, the street bet, six bytes, then the
    card count and the cards. Funds and bet are native amounts of one or three
    bytes (decode_native_amount), which is why the cards sit at no fixed offset:
    a seat with no chips left, or one facing a bet of 32 or more, moves them.
    """
    funds = decode_native_amount(state_block, _NATIVE_SEAT_FUNDS_OFFSET)
    if funds is None:
        return None
    bet = decode_native_amount(state_block, _NATIVE_SEAT_FUNDS_OFFSET + funds[1])
    if bet is None:
        return None
    count_offset = _NATIVE_SEAT_FUNDS_OFFSET + funds[1] + bet[1] + _NATIVE_SEAT_BYTES_BEFORE_CARDS
    if count_offset >= len(state_block):
        return None
    count = state_block[count_offset]
    cards = state_block[count_offset + 1 : count_offset + 1 + count]
    if count > 7 or len(cards) != count or any(card > 51 and card != _NATIVE_HIDDEN_CARD for card in cards):
        return None
    return cards


def _merge_native_card_slots(known: list[int], cards: bytes) -> bool:
    """Fold one reading of a seat's cards into ``known``; False if they disagree.

    The down cards -- the two dealt on third street and the seventh -- are a
    set, not a sequence: at the showdown the room lists them in hand-ranking
    order, so the same cards come back in other slots. When both readings show
    the same set, the earlier order is kept.
    """
    down = [index for index in _STUD_DOWN_SLOTS if index < len(known) and index < len(cards)]
    known_down = [known[index] for index in down]
    cards_down = [cards[index] for index in down]
    if (
        len(down) >= 2
        and _NATIVE_HIDDEN_CARD not in (*known_down, *cards_down)
        and sorted(known_down) == sorted(cards_down)
    ):
        reordered = bytearray(cards)
        for index in down:
            reordered[index] = known[index]
        cards = bytes(reordered)
    for index, card in enumerate(cards):
        if card == _NATIVE_HIDDEN_CARD:
            if index >= len(known):
                known.append(_NATIVE_HIDDEN_CARD)
            continue
        if index >= len(known):
            known.append(card)
        elif known[index] == _NATIVE_HIDDEN_CARD:
            known[index] = card
        elif known[index] != card:
            return False
    return True


def extract_native_stud_upcards(snapshots: list[NativeGameStateSnapshot]) -> list[dict]:
    """Each stud player's up cards, and their down cards where the capture shows them.

    Cards are read from each seat's own state block, so they belong to the
    player the seat array names (``native_seat_cards``). Readings from every
    snapshot of the hand are merged slot by slot -- a card shown later fills a
    slot hidden earlier -- and a seat whose readings disagree is dropped. The
    local player's down cards are always visible; another player's only at a
    showdown. A card appearing twice anywhere rejects the whole decode.
    """
    slots: dict[int, list[int]] = {}
    players: dict[int, NativePlayerIdentity] = {}
    conflicted: set[int] = set()
    for snapshot in snapshots:
        for player in snapshot.players:
            cards = native_seat_cards(player.state_block) if player.state_block else None
            if not cards:
                continue
            players.setdefault(player.player_id, player)
            if not _merge_native_card_slots(slots.setdefault(player.player_id, []), cards):
                conflicted.add(player.player_id)
    rows = []
    for player_id, known in slots.items():
        if player_id in conflicted or len(known) < 3:
            continue
        player = players[player_id]
        row: dict = {
            "player": player.name,
            "seat_idx": player.seat_idx,
            "up_cards": {
                street: (card_id_to_str(card) if card != _NATIVE_HIDDEN_CARD else None)
                for street, card in zip(_STUD_UPCARD_STREETS, known[2:], strict=False)
            },
        }
        if known[0] != _NATIVE_HIDDEN_CARD and known[1] != _NATIVE_HIDDEN_CARD:
            seventh = known[_STUD_SEVENTH_SLOT] if len(known) > _STUD_SEVENTH_SLOT else _NATIVE_HIDDEN_CARD
            row["down_cards"] = {
                "THIRD": [card_id_to_str(known[0]), card_id_to_str(known[1])],
                "SEVENTH": card_id_to_str(seventh) if seventh != _NATIVE_HIDDEN_CARD else None,
            }
        rows.append(row)
    shown = [card for known in slots.values() for card in known if card != _NATIVE_HIDDEN_CARD]
    if len(shown) != len(set(shown)):
        return []
    return rows


def native_stud_local_player(snapshots: list[NativeGameStateSnapshot], login_name: str | None) -> str | None:
    """The player this client is, in a stud hand: the login when captured, else the one whose down cards show.

    A client sees no down cards but its own player's until someone is all in or
    the hand reaches a showdown, so on the first snapshot that deals the cards a
    single seat showing both third-street down cards is the local player.
    Hand.py needs to know it: StudHand.join_holecards only treats visible down
    cards as a player's own when that player is the hero, and otherwise shifts
    them into the up-card columns.
    """
    names = {player.name for snapshot in snapshots for player in snapshot.players}
    if login_name is not None:
        return login_name if login_name in names else None
    for snapshot in snapshots:
        if _STUD_ROUND_STREETS.get(snapshot.round_number) not in _STUD_BETTING_STREETS:
            continue
        dealt = {
            player.name: cards
            for player in snapshot.players
            if (cards := native_seat_cards(player.state_block)) is not None and len(cards) >= 3
        }
        if not dealt:
            continue
        seeing = [name for name, cards in dealt.items() if _NATIVE_HIDDEN_CARD not in cards[:2]]
        return seeing[0] if len(seeing) == 1 else None
    return None


def native_stud_hole_cards(rows: list[dict], participants: set[str]) -> list[dict]:
    """The cards a stud hand deals each participant, per street, for Hand.addPlayerCards.

    Third street is the two down cards (when known) and the door card; fourth
    to sixth one up card each; seventh the last down card, when known -- the
    shape the text importers give StudHand.
    """
    entries = []
    for row in rows:
        if row["player"] not in participants:
            continue
        down = row.get("down_cards") or {}
        up = row["up_cards"]
        if up.get("THIRD") is None:
            continue
        entries.append(
            {
                "player": row["player"],
                "street": "THIRD",
                "open": [up["THIRD"]],
                "closed": list(down.get("THIRD") or []),
                "dealt": True,
            }
        )
        for street in _STUD_UPCARD_STREETS[1:]:
            if up.get(street) is not None:
                entries.append({"player": row["player"], "street": street, "open": [up[street]], "closed": []})
        if down.get("SEVENTH"):
            entries.append({"player": row["player"], "street": "SEVENTH", "open": [], "closed": [down["SEVENTH"]]})
    return entries


def derive_native_used_hole_cards(evaluated_cards: tuple[str, ...], board: tuple[str, ...]) -> tuple[str, ...]:
    """Subtract community cards from a five-card evaluated combination."""
    remaining_board = Counter(board)
    used_hole_cards = []
    for card in evaluated_cards:
        if remaining_board[card]:
            remaining_board[card] -= 1
        else:
            used_hole_cards.append(card)
    return tuple(used_hole_cards)


def _build_native_showdown(
    collections: list[dict], evaluated_hands: set[tuple[str, ...]], final_board: tuple[str, ...]
) -> dict | None:
    if len(collections) != 1 or len(evaluated_hands) != 1 or not final_board:
        return None
    evaluated_cards = next(iter(evaluated_hands))
    used_hole_cards = derive_native_used_hole_cards(evaluated_cards, final_board)
    if not 1 <= len(used_hole_cards) <= 2:
        return None
    return {
        "player": collections[0]["player"],
        "evaluated_cards": list(evaluated_cards),
        "used_hole_cards": list(used_hole_cards),
        "source": "unique_native_type_10_minus_board",
        "complete_private_hand": False,
    }


def _native_stud_action_amount_evidence(action: str, street: str, structure: dict | None) -> dict:
    if action in {"fold", "check"}:
        return {"amount_native": 0, "amount_evidence_source": "zero_amount_action"}
    if not structure:
        return {}
    if action == "ante":
        return {"amount_native": structure["ante"], "amount_evidence_source": structure["source"]}
    if action == "bring_in":
        return {"amount_native": structure["bring_in"], "amount_evidence_source": structure["source"]}
    fixed_bet = structure["small_bet"] if street in {"THIRD", "FOURTH"} else structure["big_bet"]
    if action == "bet" and street in {"THIRD", "FOURTH", "FIFTH", "SIXTH", "SEVENTH"}:
        return {"amount_native": fixed_bet, "amount_evidence_source": structure["source"]}
    if action == "raise" and street in {"THIRD", "FOURTH", "FIFTH", "SIXTH", "SEVENTH"}:
        return {"raise_increment_native": fixed_bet, "amount_evidence_source": structure["source"]}
    return {}


def _advance_anonymous_stud_action(state: dict, action: str, street: str, structure: dict) -> bool:
    if not state["valid"]:
        return False
    fixed_bet = structure["small_bet"] if street in {"THIRD", "FOURTH"} else structure["big_bet"]
    if action == "bring_in":
        state["current"] = structure["bring_in"]
    elif action == "bet":
        state["current"] = fixed_bet
    elif action == "raise" and state["current"] > 0:
        state["current"] = (
            structure["small_bet"]
            if street == "THIRD" and state["current"] == structure["bring_in"]
            else state["current"] + fixed_bet
        )
    else:
        return False
    return True


def _add_native_stud_stateful_amounts(actions: list[dict], steps: list[dict], structure: dict) -> None:
    named = {(action["step_num"], action["event_index"]): action for action in actions}
    states: dict[str, dict] = {}
    monetary = {"bring_in", "call", "bet", "raise"}
    for step in steps:
        for event in step["native_events"]:
            action_name = event.get("action_name_evidence")
            street = event.get("action_street_evidence")
            if action_name not in monetary or street not in {"THIRD", "FOURTH", "FIFTH", "SIXTH", "SEVENTH"}:
                continue
            state = states.setdefault(street, {"valid": True, "current": 0, "committed": {}})
            action = named.get((step["step_num"], event.get("event_index", 0)))
            if action is None:
                if not _advance_anonymous_stud_action(state, action_name, street, structure):
                    state["valid"] = False
                continue
            player = action["player"]
            committed = state["committed"].get(player, 0)
            if action_name == "bring_in":
                state["committed"][player] = structure["bring_in"]
                state["current"] = structure["bring_in"]
            elif action_name == "bet":
                amount = action["amount_native"]
                state["committed"][player] = committed + amount
                state["current"] = committed + amount
            elif action_name == "call" and state["valid"] and state["current"] > committed:
                amount = state["current"] - committed
                action.update(
                    amount_native=amount,
                    amount_evidence_source="complete_named_native_betting_prefix",
                )
                state["committed"][player] = state["current"]
            elif action_name == "raise" and state["valid"] and state["current"] > 0:
                fixed_bet = structure["small_bet"] if street in {"THIRD", "FOURTH"} else structure["big_bet"]
                raise_to = (
                    structure["small_bet"]
                    if street == "THIRD" and state["current"] == structure["bring_in"]
                    else state["current"] + fixed_bet
                )
                action.update(
                    amount_native=raise_to - committed,
                    raise_to_native=raise_to,
                    amount_evidence_source="complete_named_native_betting_prefix",
                )
                state["committed"][player] = raise_to
                state["current"] = raise_to
            else:
                state["valid"] = False


def _add_native_stud_amount_minimums(actions: list[dict], structure: dict) -> None:
    """Record fixed-limit lower bounds without presenting them as exact amounts."""
    committed: dict[tuple[str, str], int] = {}
    for action in actions:
        key = (action["street"], action["player"])
        player_committed = committed.get(key, 0)
        if "amount_native" in action and action["action"] in {"bring_in", "call", "bet", "raise"}:
            committed[key] = player_committed + action["amount_native"]
            continue
        if action["action"] not in {"call", "raise"}:
            continue
        street = action["street"]
        if street == "THIRD":
            target = (
                structure["bring_in"]
                if action["action"] == "call" and player_committed == 0
                else structure["small_bet"]
            )
            minimum = max(0, target - player_committed)
        else:
            minimum = structure["small_bet"] if street == "FOURTH" else structure["big_bet"]
        action.update(
            amount_native_minimum=minimum,
            amount_minimum_evidence_source="fixed_limit_action_without_complete_betting_prefix",
        )


def _build_native_action_evidence(steps: list[dict], stud_betting_structure: dict | None = None) -> list[dict]:
    actions: list[dict] = []
    for step in steps:
        for event in step["native_events"]:
            if "action_name_evidence" not in event or "player_name_evidence" not in event:
                continue
            action = {
                "sequence": len(actions) + 1,
                "step_num": step["step_num"],
                "event_index": event.get("event_index", 0),
                "street": event["action_street_evidence"],
                "player": event["player_name_evidence"],
                "action": event["action_name_evidence"],
                "seat_idx": None,
                "native_index": event["native_index"],
                "funds_byte": event["funds_byte"],
                "source": event["player_evidence_source"],
                "raw_hex": event["raw_hex"],
            }
            action.update(
                _native_stud_action_amount_evidence(action["action"], action["street"], stud_betting_structure)
            )
            actions.append(action)
    if stud_betting_structure:
        _add_native_stud_stateful_amounts(actions, steps, stud_betting_structure)
        _add_native_stud_amount_minimums(actions, stud_betting_structure)
    return actions


def _build_native_stud_action_context(steps: list[dict], family: str) -> tuple[dict | None, dict | None, list[dict]]:
    forced_bets = extract_native_stud_forced_bets(steps) if family == "stud" else None
    betting_structure = derive_native_stud_betting_structure(forced_bets) if forced_bets else None
    return forced_bets, betting_structure, _build_native_action_evidence(steps, betting_structure)


def audit_native_stud_accounting(
    action_evidence: list[dict],
    forced_bets: dict | None,
    collections: list[dict],
    returned: list[dict],
) -> dict:
    """Compare decoded Stud contributions with the final settlement identity."""
    ante_total = sum(item["amount_native"] for item in (forced_bets or {}).get("antes", []))
    exact_action_total = sum(
        action["amount_native"]
        for action in action_evidence
        if action["action"] != "ante" and "amount_native" in action
    )
    minimum_action_total = sum(action.get("amount_native_minimum", 0) for action in action_evidence)
    collection_total = sum(item["amount_native"] for item in collections)
    returned_total = sum(item["amount_native"] for item in returned)
    required_contribution_total = collection_total + returned_total
    decoded_minimum_total = ante_total + exact_action_total + minimum_action_total
    unexplained_minimum = max(0, required_contribution_total - decoded_minimum_total)
    return {
        "ante_total_native": ante_total,
        "exact_action_total_native": exact_action_total,
        "bounded_action_minimum_total_native": minimum_action_total,
        "collection_total_native": collection_total,
        "returned_total_native": returned_total,
        "required_contribution_total_native": required_contribution_total,
        "decoded_contribution_minimum_native": decoded_minimum_total,
        "unexplained_contribution_minimum_native": unexplained_minimum,
        "complete": unexplained_minimum == 0 and not minimum_action_total,
    }


_NATIVE_SEAT_FUNDS_STACK_SOURCE = "native_seat_funds_closed_ledger"


def _apply_native_seat_ledger(native_players: list[dict], ledger: dict | None) -> None:
    """Give each player the starting stack a closed seat ledger proved."""
    if not ledger or not ledger["closed"]:
        return
    for native_player in native_players:
        stack = ledger["starting_stacks"].get(native_player["name"])
        if stack is not None:
            native_player["starting_stack"] = stack
            native_player["starting_stack_source"] = _NATIVE_SEAT_FUNDS_STACK_SOURCE


def _native_envelope_holecards(
    family: str,
    stud_cards: list[dict],
    hero_hole_cards: dict | None,
    actions: list[dict],
    collections: list[dict],
) -> list[dict]:
    """The envelope's hole cards: every stud participant's, else the local Omaha hand."""
    if family == "stud":
        participants = {action["player"] for action in actions}
        participants.update(item["player"] for item in collections if item.get("player"))
        return native_stud_hole_cards(stud_cards, participants)
    return [hero_hole_cards] if hero_hole_cards else []


def _native_amounts_paid(action_evidence: list[dict]) -> tuple[Counter[str], Counter[str]]:
    """What each player put in over the hand, and within its first snapshot."""
    paid: Counter[str] = Counter()
    paid_in_first_snapshot: Counter[str] = Counter()
    for action in action_evidence:
        amount = action.get("amount_native")
        if action.get("action") not in _NATIVE_MONETARY_ACTIONS or not isinstance(amount, int):
            continue
        paid[action["player"]] += amount
        if action.get("step_num") == 1:
            paid_in_first_snapshot[action["player"]] += amount
    return paid, paid_in_first_snapshot


_NATIVE_MONETARY_ACTIONS = frozenset({"ante", "small_blind", "big_blind", "bring_in", "call", "bet", "raise"})


def audit_native_seat_ledger(
    snapshots: list[NativeGameStateSnapshot],
    hand_seats: dict[int, NativePlayerIdentity],
    action_evidence: list[dict],
    collections: list[dict],
    returned: list[dict],
) -> dict:
    """Each player's starting stack, kept only if their whole hand balances.

    A seat's funds are exact (decode_native_amount) and a snapshot's funds
    already reflect the actions it lists, so the stack a player sat down with is
    the first snapshot's funds plus what that snapshot shows them paying -- the
    antes. The figure is trusted only when it closes: starting stack, less every
    action the player made, plus what they collected and had returned, must be
    the funds the last snapshot shows. That one identity checks the seat, the
    funds decoding and every attributed amount at once, for every player who
    took part.
    """
    paid, paid_in_first_snapshot = _native_amounts_paid(action_evidence)
    received: Counter[str] = Counter()
    for item in (*collections, *returned):
        if isinstance(item.get("player"), str):
            received[item["player"]] += item.get("amount_native") or 0
    participants = {action["player"] for action in action_evidence} | set(received)
    seated_names = {player.name for player in hand_seats.values()}
    opening = {
        player.name: player.stack_units
        for player in (snapshots[0].players if snapshots else ())
        if player.stack_units is not None
    }
    closing = {
        player.name: player.stack_units
        for snapshot in snapshots
        for player in snapshot.players
        if player.stack_units is not None
    }

    starting_stacks: dict[str, int] = {}
    mismatches: list[dict] = []
    for name in sorted(participants):
        if name not in seated_names or name not in opening or name not in closing:
            mismatches.append({"player": name, "reason": "seat or funds not observed"})
            continue
        start = opening[name] + paid_in_first_snapshot[name]
        expected = start - paid[name] + received[name]
        if expected != closing[name]:
            mismatches.append({"player": name, "expected_native": expected, "observed_native": closing[name]})
            continue
        starting_stacks[name] = start
    return {
        "closed": bool(participants) and not mismatches,
        "starting_stacks": starting_stacks,
        "mismatches": mismatches,
        "source": "native_seat_funds",
    }


def add_native_funds_byte_amounts_if_conserved(
    actions: list[dict], collections: list[dict], returned: list[dict]
) -> bool:
    """Promote one-byte action amounts only when they exactly conserve settlement.

    An ante is money the player put in, so it belongs on the contribution side of
    the identity. Leaving it out did not merely lose the ante: the settlement it
    was compared against (collections plus returns) always included that money,
    so the totals could never agree and *nothing* was promoted. A bomb pot, which
    is antes and no blinds, therefore failed conservation outright -- in the
    captured hand below, 12 + 12 ante and a 4 bet settle as 24 collected plus 4
    returned, and the check saw 4 against 28. The hand was never importable, its
    ante total read as zero, and both of its boards went with it.
    """
    monetary = _NATIVE_MONETARY_ACTIONS
    target = sum(item["amount_native"] for item in collections) + sum(item["amount_native"] for item in returned)
    candidate_total = sum(action["funds_byte"] for action in actions if action["action"] in monetary)
    if not target or candidate_total != target:
        return False
    for action in actions:
        if action["action"] in monetary:
            action.update(
                amount_native=action["funds_byte"],
                amount_evidence_source="native_funds_byte_exact_settlement_conservation",
            )
    return True


def extract_native_blind_structure(actions: list[dict]) -> dict:
    """Return exact blinds only when both forced actions have proven amounts."""
    small = next(
        (
            action["amount_native"]
            for action in actions
            if action["action"] == "small_blind" and "amount_native" in action
        ),
        0,
    )
    big = next(
        (
            action["amount_native"]
            for action in actions
            if action["action"] == "big_blind" and "amount_native" in action
        ),
        0,
    )
    return {"sb": small, "bb": big} if small and big else {"sb": 0, "bb": 0}


_NATIVE_CANONICAL_ACTION_TYPES = {
    # Hand.py routes this to addAnte (ACTION_METHOD_BY_TYPE). Without it,
    # build_native_canonical_actions refused every hand carrying an ante --
    # an unmapped action type makes it return no actions at all.
    "ante": "ante",
    "small_blind": "small blind",
    "big_blind": "big blind",
    "bring_in": "bringin",
    "call": "calls",
    "bet": "bets",
    "raise": "raises",
    "fold": "folds",
    "check": "checks",
}


def build_native_canonical_actions(
    action_evidence: list[dict], returned: list[dict], *, stud: bool = False, draw: bool = False
) -> list[dict]:
    """Convert exact native increments to Hand.py action semantics.

    Native raise amounts are additional chips committed by the player. Hand.py's
    ``addRaiseTo`` instead expects that player's total contribution on the
    street, including a blind already posted on PREFLOP.

    In stud the first bet or raise on third street after the bring-in brings it
    up to a full small bet: the room records it as a raise (or a bet), Hand.py
    and every stud history call it a completion.
    """
    if any(action.get("player") is None or action.get("amount_native") is None for action in action_evidence):
        return []

    actions: list[dict] = []
    contributed: dict[tuple[str, str], int] = {}
    last_street_by_player: dict[str, str] = {}
    third_completed = False
    for evidence in action_evidence:
        native_type = evidence.get("action")
        if not isinstance(native_type, str):
            return []
        action_type = _NATIVE_CANONICAL_ACTION_TYPES.get(native_type)
        if action_type is None:
            return []
        player = evidence["player"]
        street = evidence["street"]
        amount = evidence["amount_native"]
        contribution_street = ("DEAL" if draw else "PREFLOP") if native_type in {"small_blind", "big_blind"} else street
        key = (contribution_street, player)
        contributed[key] = contributed.get(key, 0) + amount
        action = {"type": action_type, "player": player, "street": street, "amount": amount}
        if stud and street == "THIRD" and native_type in {"bet", "raise"} and not third_completed:
            third_completed = True
            action.update(type="completes", to=contributed[key])
        elif native_type == "raise":
            action["to"] = contributed[key]
        actions.append(action)
        last_street_by_player[player] = contribution_street

    for item in returned:
        player = item.get("player")
        amount = item.get("amount_native")
        if not isinstance(player, str) or amount is None:
            return []
        street = last_street_by_player.get(player)
        if street is None:
            return []
        actions.append({"type": "uncalled", "player": player, "street": street, "amount": amount})
    return actions


def _native_draw_actions(  # noqa: C901, PLR0912 - validate ordered wire and dealer events together
    category: str,
    steps: list[dict],
    draws: list[dict],
    evidence: list[dict],
) -> list[dict] | None:
    """Match dealer draw counts to seat-labelled native draw events.

    The wire identifies the seat and whether cards were drawn. Only the
    dealer identifies the count. Unknown type-9 events or unmatched dealer
    messages prevent reconstruction.
    """
    streets = (
        {"final": "DRAWONE"}
        if category in _SINGLE_NATIVE_DRAW_CATEGORIES
        else {"first": "DRAWONE", "second": "DRAWTWO", "final": "DRAWTHREE"}
    )
    rounds = (
        {2: "final", 3: "final"}
        if category in _SINGLE_NATIVE_DRAW_CATEGORIES
        else {2: "first", 3: "first", 4: "second", 5: "second", 6: "final", 7: "final"}
    )
    terminal = 4 if category in _SINGLE_NATIVE_DRAW_CATEGORIES else 8
    pending = list(draws)
    by_event = {(a["step_num"], a["event_index"]): a for a in evidence}
    participants = {a["player"] for a in evidence}
    folded: set[str] = set()
    expected: dict[str, set[str]] = {}
    drawn: dict[str, set[str]] = {}
    ordered = []
    draw_starts = {2: "DRAWONE"} if category == "27_1draw" else {2: "DRAWONE", 4: "DRAWTWO", 6: "DRAWTHREE"}
    for step in steps:
        # A reached draw round requires decisions even if all later bets are
        # absent because the remaining players are all-in.
        for start, street in draw_starts.items():
            if step["native_round"] > start and len(participants - folded) > 1:
                expected.setdefault(street, participants - folded)
        for event in step["native_events"]:
            if event["type_code"] != 9:
                continue
            code = event["action_code"]
            key = (step["step_num"], event["event_index"])
            if code in _NATIVE_ACTION_LABELS:
                if key not in by_event:
                    return None
                action = by_event[key]
                if action["street"] in _DRAW_STREETS:
                    expected.setdefault(action["street"], participants - folded)
                ordered.append({"bet": action})
                if action["action"] == "fold":
                    folded.add(action["player"])
            elif code in (18, 19):
                ordinal = rounds.get(step["native_round"])
                player = event.get("player_name_evidence")
                if ordinal is None or player is None:
                    return None
                matches = [
                    i
                    for i, draw in enumerate(pending)
                    if draw["draw"] == ordinal
                    and draw["player"] == player
                    and 0 <= draw["cards_drawn"] <= (4 if category == "badugi" else 5)
                    and (draw["cards_drawn"] == 0) == (code == 19)
                ]
                if len(matches) != 1 or event["funds"] != 0:
                    return None
                draw = pending.pop(matches[0])
                street = streets[ordinal]
                expected.setdefault(street, participants - folded)
                if player not in expected[street] or player in drawn.setdefault(street, set()):
                    return None
                drawn[street].add(player)
                ordered.append(
                    {
                        "draw": {
                            "type": "stands pat" if not draw["cards_drawn"] else "discards",
                            "player": player,
                            "street": streets[ordinal],
                            "num": draw["cards_drawn"],
                        }
                    }
                )
            elif (
                code not in (10, 11, 16)
                or step["native_round"] < terminal
                or event["funds"] != 0
                or "player_name_evidence" not in event
            ):
                return None
        for start, street in draw_starts.items():
            if step["native_round"] == start and len(participants - folded) > 1:
                expected.setdefault(street, participants - folded)
    if pending or any(drawn.get(street, set()) != players for street, players in expected.items()):
        return None
    return ordered


def _native_draw_ante(
    evidence: list[dict],
    seats: dict[int, NativePlayerIdentity],
    opening: list[NativeGameStateSnapshot],
    previous: dict[str, int],
    collections: list[dict],
    returned: list[dict],
) -> list[dict]:
    """Prove a uniform unannounced ante from consecutive seat balances.

    Only the immediately preceding completed hand supplies the opening
    baseline. The caller still requires the current hand's per-seat ledger
    and total settlement to close.
    """
    if not opening or not previous or not evidence:
        return []
    participants = {a["player"] for a in evidence} | {c["player"] for c in collections}
    first = {p.name: p.stack_units for p in opening[0].players if p.stack_units is not None}
    paid: Counter[str] = Counter()
    for action in evidence:
        if action["step_num"] == 1 and action["action"] in _NATIVE_MONETARY_ACTIONS:
            paid[action["player"]] += action["funds_byte"]
    if any(n not in previous or first.get(n) is None for n in participants):
        return []
    differences = {previous[n] - first[n] - paid[n] for n in participants}
    if len(differences) != 1 or (ante := differences.pop()) <= 0:
        return []
    if not participants <= {p.name for p in seats.values()}:
        return []
    paid_total = sum(a["funds_byte"] for a in evidence if a["action"] in _NATIVE_MONETARY_ACTIONS)
    settlement = sum(c["amount_native"] for c in (*collections, *returned))
    if paid_total + ante * len(participants) != settlement:
        return []
    return [
        {
            "sequence": 0,
            "step_num": 1,
            "event_index": -1,
            "street": "BLINDSANTES",
            "player": name,
            "action": "ante",
            "native_index": seat,
            "funds_byte": ante,
            "source": "consecutive_closed_seat_balances",
        }
        for seat, player in sorted(seats.items())
        if (name := player.name) in participants
    ]


def _merge_native_draw_actions(ordered: list[dict], evidence: list[dict], returned: list[dict]) -> list[dict]:
    """Interleave verified draw decisions with betting actions on each street."""
    canonical = build_native_canonical_actions(evidence, returned, draw=True)
    if not canonical:
        return []
    antes = sum(a["action"] == "ante" for a in evidence)
    result = canonical[:antes]
    betting = iter(canonical[antes : len(evidence)])
    for entry in ordered:
        result.append(next(betting) if "bet" in entry else entry["draw"])
    result.extend(canonical[len(evidence) :])
    return result


def _native_draw_visible_cards(
    snapshots: list[NativeGameStateSnapshot], steps: list[dict], category: str, login: str | None
) -> tuple:
    """Keep only complete observed holdings, with their actual street."""
    count = 4 if category == "badugi" else 5
    initial: dict[str, Any] = {}
    final: dict[str, Any] = {}
    showdown_round = 4 if category in _SINGLE_NATIVE_DRAW_CATEGORIES else 8
    shown_seats = {
        event["native_index"]
        for step in steps
        if step["native_round"] >= showdown_round
        for event in step["native_events"]
        if event["type_code"] == 9 and event["action_code"] == 10
    }
    for snap in snapshots:
        for player in snap.players:
            cards = native_seat_cards(player.state_block)
            if not cards or len(cards) != count or len(set(cards)) != count or max(cards) > 51:
                continue
            row = [card_id_to_str(card) for card in cards]
            if snap.round_number == 1:
                initial.setdefault(player.name, row)
            elif snap.round_number >= showdown_round and player.seat_idx in shown_seats:
                final[player.name] = row
    # A single visible initial holding identifies the local player before
    # showdown. A login, when present, takes precedence.
    hero = login if login in initial else next(iter(initial)) if login is None and len(initial) == 1 else None
    rows = [
        {"player": name, "street": "DEAL", "cards": cards, "dealt": name == hero}
        for name, cards in initial.items()
        if name == hero
    ]
    last_street = "DRAWONE" if category in _SINGLE_NATIVE_DRAW_CATEGORIES else "DRAWTHREE"
    rows.extend({"player": name, "street": last_street, "cards": cards, "shown": True} for name, cards in final.items())
    return hero, rows


def extract_native_hero_hole_cards(
    snapshots: list[NativeGameStateSnapshot], local_player: str | None, expected_count: int
) -> dict | None:
    """Decode the local player's own seat block, including the first seat."""
    if local_player is None or expected_count < 1:
        return None
    deals = set()
    for snapshot in snapshots:
        if snapshot.round_number != 1:
            continue
        for player in snapshot.players:
            if player.name != local_player:
                continue
            cards = native_seat_cards(player.state_block) if player.state_block else None
            if cards and len(cards) == expected_count and all(card <= 51 for card in cards):
                if len(set(cards)) != expected_count:
                    return None
                deals.add(tuple(sorted(cards)))
    if len(deals) != 1:
        return None
    return {"player": local_player, "cards": [card_id_to_str(card) for card in next(iter(deals))],
            "street": "PREFLOP", "source": "native_private_seat_state"}


def _native_hand_seat_map(snapshots: list[NativeGameStateSnapshot]) -> dict[int, NativePlayerIdentity]:
    """Who sat in each seat during one hand, from the snapshots' seat arrays.

    Nobody changes seat inside a hand, so every snapshot whose seat array
    decoded must agree; a seat two snapshots disagree on, or a player found in
    two seats, is left out rather than resolved by a guess.
    """
    seated: dict[int, NativePlayerIdentity] = {}
    conflicted: set[int] = set()
    for snapshot in snapshots:
        for player in snapshot.players:
            if player.seat_idx is None:
                continue
            existing = seated.setdefault(player.seat_idx, player)
            if existing.player_id != player.player_id:
                conflicted.add(player.seat_idx)
    seats_by_player = Counter(player.player_id for seat, player in seated.items() if seat not in conflicted)
    return {
        seat: player
        for seat, player in seated.items()
        if seat not in conflicted and seats_by_player[player.player_id] == 1
    }


def extract_native_stud_forced_bets(steps: list[dict]) -> dict:
    """Return exact native Stud antes and a conservatively derived bring-in.

    In the observed Stud/Stud H/L/Razz tournament states, type-9 action 4
    carries the exact ante in native tournament chips.  Action 5 identifies the
    bring-in index; its amount is the room's consistently observed 5/2 ante.
    Player and seat attribution remain unresolved.
    """
    ante_events = [
        event
        for step in steps
        for event in step["native_events"]
        if event["type_code"] == 9
        and event["action_code"] == 4
        and event.get("action_street_evidence") == "BLINDSANTES"
    ]
    ante_amounts = {event["funds_byte"] for event in ante_events if event["funds_byte"] > 0}
    native_indexes = [event["native_index"] for event in ante_events]
    if len(ante_amounts) != 1 or len(native_indexes) != len(set(native_indexes)):
        return {"antes": [], "bring_in": None}

    ante_amount = next(iter(ante_amounts))
    antes = []
    for event in ante_events:
        ante = {
            "native_index": event["native_index"],
            "seat_idx": None,
            "amount_native": ante_amount,
            "source": "swc_native_action_4",
        }
        if "player_name_evidence" in event:
            ante["player"] = event["player_name_evidence"]
            ante["player_evidence_source"] = event["player_evidence_source"]
        antes.append(ante)
    bring_in_events = [
        event
        for step in steps
        for event in step["native_events"]
        if event["type_code"] == 9 and event["action_code"] == 5 and event.get("action_street_evidence") == "THIRD"
    ]
    bring_in = None
    if len(bring_in_events) == 1 and ante_amount * 5 % 2 == 0:
        event = bring_in_events[0]
        bring_in = {
            "native_index": event["native_index"],
            "seat_idx": None,
            "amount_native": ante_amount * 5 // 2,
            "source": "swc_native_action_5_and_observed_ante_ratio",
        }
        if "player_name_evidence" in event:
            bring_in["player"] = event["player_name_evidence"]
            bring_in["player_evidence_source"] = event["player_evidence_source"]
    return {"antes": antes, "bring_in": bring_in}


def derive_native_stud_betting_structure(forced_bets: dict) -> dict | None:
    """Derive the observed SwC fixed-limit Stud structure from exact antes."""
    ante_amounts = {ante["amount_native"] for ante in forced_bets["antes"]}
    if len(ante_amounts) != 1:
        return None
    ante = next(iter(ante_amounts))
    return {
        "ante": ante,
        "bring_in": ante * 5 // 2,
        "small_bet": ante * 5,
        "big_bet": ante * 10,
        "source": "swc_observed_fixed_limit_stud_ante_ratios",
    }


def native_stud_gametype_stakes(structure: dict | None, limit_type: str, *, tournament: bool = False) -> dict:
    """The gametype's ``sb``/``bb``/``ante`` for a stud hand, from its derived structure.

    Stud has no blinds, so ``extract_native_blind_structure`` always answered
    0/0 and the envelope said nothing about stakes the capture had worked out
    exactly (#829). fpdb stores a fixed-limit game's stakes the way the room's
    own text history is parsed (``SealsWithClubsToFpdb.determineGameType``): a
    ``10/20`` table becomes ``sb`` 5 and ``bb`` 10, half the small bet and the
    small bet. The ante is exact whatever the limit, since it is read rather than
    derived; the bets are written only for a fixed-limit table, which is the only
    kind the observed ratios were taken from.

    Half an odd small bet is half a native unit. In a tournament that unit is a
    chip and the text importer writes the half as it is (a ``15/30`` level is
    ``sb`` 7.50), so the same 7.5 is written here and both paths land on one
    gametype; the ratios themselves are confirmed on every level of a real
    freeroll, bring-in rounding down included (ante 3: bring-in 7, bets 15/30).
    At a cash table the unit is a cent, where a half cent has no gametype of its
    own to match, so the bets are left at 0 there.
    """
    if not structure:
        return {"sb": 0, "bb": 0, "ante": 0}
    stakes: dict = {"sb": 0, "bb": 0, "ante": structure["ante"]}
    if limit_type == "fl" and (structure["small_bet"] % 2 == 0 or tournament):
        half = structure["small_bet"] / 2
        stakes["sb"] = int(half) if half.is_integer() else half
        stakes["bb"] = structure["small_bet"]
    return stakes


def _native_hand_stakes(
    family: str, stud_structure: dict | None, limit_type: str, actions: list[dict], *, tournament: bool = False
) -> dict:
    """The gametype's ``sb``/``bb``/``ante``: from the stud structure, else from the blinds."""
    if family == "stud":
        return native_stud_gametype_stakes(stud_structure, limit_type, tournament=tournament)
    return {**extract_native_blind_structure(actions), "ante": 0}


def audit_native_hand(
    steps: list[dict],
    collections: list[dict],
    *,
    action_evidence: list[dict] | None = None,
    stud_accounting: dict | None = None,
    settlement_conservation_complete: bool = False,
    private_cards_complete: bool = False,
    initial_stacks_complete: bool = False,
    dealer_hand_started: bool = False,
    dealer_hand_complete: bool = False,
) -> dict:
    """Report whether captured native evidence is sufficient for FPDB import."""
    type_9_events = [event for step in steps for event in step["native_events"] if event.get("type_code") == 9]
    poker_events = [event for step in steps for event in step["native_events"] if "action_name_evidence" in event]
    unresolved = [event for event in poker_events if "player_name_evidence" not in event]
    unresolved_by_action = dict(sorted(Counter(event["action_name_evidence"] for event in unresolved).items()))
    unresolved_forced = [
        event for event in unresolved if event["action_name_evidence"] in {"ante", "small_blind", "big_blind"}
    ]
    unresolved_betting = [event for event in unresolved if event not in unresolved_forced]
    unresolved_betting_by_street = dict(
        sorted(Counter(event.get("action_street_evidence", "UNKNOWN") for event in unresolved_betting).items())
    )
    action_evidence = action_evidence or []
    exact_amount_actions = [action for action in action_evidence if "amount_native" in action]
    minimum_amount_actions = [action for action in action_evidence if "amount_native_minimum" in action]
    observed_actions = {event["action_name_evidence"] for event in poker_events}
    reasons = []
    if unresolved:
        reasons.append(f"{len(unresolved)} native action event(s) have no proven player")
    if not {"small_blind", "big_blind"}.issubset(observed_actions):
        reasons.append("hand start is not fully observed (small and big blinds required)")
    if not collections:
        reasons.append("settlement/collection is not observed")
    if stud_accounting and stud_accounting["unexplained_contribution_minimum_native"]:
        reasons.append(
            f"at least {stud_accounting['unexplained_contribution_minimum_native']} native contribution units "
            "are absent from captured actions"
        )
    if not private_cards_complete:
        reasons.append("required private cards are not decoded")
    if not settlement_conservation_complete:
        reasons.append("exact action amounts are not proven by settlement conservation")
    if not initial_stacks_complete:
        reasons.append("exact starting stacks are not decoded")
    return {
        "importable": False,
        "status": "capture_only",
        "native_type_9_event_count": len(type_9_events),
        "resolved_native_type_9_player_count": sum("player_name_evidence" in event for event in type_9_events),
        "poker_event_count": len(poker_events),
        "resolved_poker_event_count": len(poker_events) - len(unresolved),
        "unresolved_poker_event_count": len(unresolved),
        "unresolved_by_action": unresolved_by_action,
        "unresolved_forced_bet_event_count": len(unresolved_forced),
        "unresolved_betting_event_count": len(unresolved_betting),
        "unresolved_betting_by_street": unresolved_betting_by_street,
        "resolved_action_amount_count": len(exact_amount_actions),
        "resolved_action_amount_total": len(action_evidence),
        "bounded_action_amount_count": len(minimum_amount_actions),
        "captured_action_players_complete": not unresolved_betting,
        "complete_action_players": not unresolved,
        "settlement_conservation_complete": settlement_conservation_complete
        or bool(stud_accounting and stud_accounting["complete"]),
        "has_small_blind": "small_blind" in observed_actions,
        "has_big_blind": "big_blind" in observed_actions,
        "has_collection": bool(collections),
        "dealer_hand_started": dealer_hand_started,
        "dealer_hand_complete": dealer_hand_complete,
        "reasons": reasons,
    }


def extract_dealer_message(message: NativeProtocolMessage) -> NativeDealerMessage | None:
    """Extract native chat records (message class 0) without guessing snapshots."""
    if len(message.payload) < 2 or int.from_bytes(message.payload[:2], "little") != 0:
        return None
    strings = [value.decode("utf-8", "replace") for value in _PRINTABLE.findall(message.payload)]
    timestamp = next((value for value in strings if _TIMESTAMP.fullmatch(value)), None)
    dealer_index = next((index for index, value in enumerate(strings) if value.startswith("Dealer")), None)
    if timestamp is None or dealer_index is None or dealer_index + 1 >= len(strings):
        return None
    rich_text = strings[dealer_index + 1]
    plain_text = html.unescape(_TAG.sub("", rich_text)).strip()
    table_id = int.from_bytes(message.payload[6:10], "little") if len(message.payload) >= 10 else None
    return NativeDealerMessage(
        timestamp=timestamp,
        text=plain_text,
        table_id=table_id,
        peer_port=message.peer_port,
    )


def parse_native_dealer_win(text: str, *, tournament: bool) -> dict | None:
    """Parse an exact Dealer-chat collection amount without assigning a seat."""
    match = _DEALER_WIN_TEXT.match(text)
    if match is None:
        return None
    amount_displayed = match.group("amount")
    displayed_decimal = Decimal(amount_displayed.replace(",", ""))
    money_type = "T" if tournament else "R"
    scale = 1 if tournament else 100
    native_decimal = displayed_decimal * scale
    if native_decimal != int(native_decimal):
        return None
    return {
        "player": match.group("name"),
        "seat_idx": None,
        "amount_native": int(native_decimal),
        "amount_displayed": amount_displayed,
        "money_type": money_type,
        "native_units_per_display_unit": scale,
        "source": "swc_native_dealer_chat",
        "text": text,
    }


def parse_native_dealer_draw(text: str) -> dict | None:
    """Parse a draw-game Dealer line into an exact per-player draw count.

    Handles ``First/Second/Final draw: <player> draws N`` and ``... stands pat``.
    The draw round is kept as the dealer's own ordinal (``first``/``second``/
    ``final``); ``stands_pat`` means zero cards drawn. No seat is claimed.
    """
    match = _DEALER_DRAW_TEXT.match(text)
    if match is None:
        return None
    count = match.group("count")
    return {
        "draw": match.group("ordinal").lower(),
        "player": match.group("name"),
        "seat_idx": None,
        "cards_drawn": int(count) if count is not None else 0,
        "stands_pat": count is None,
        "source": "swc_native_dealer_chat",
        "text": text,
    }


# A mixed-game table announces each rotation with a class-26 message shaped
# "Game changes to <NL|PL|FL> <game label> <small>/<big>". Resolve the public
# game label without guessing the unseen numeric `gt` code.
_GAME_CHANGE_TEXT = re.compile(r"^Game changes to (?P<limit>NL|PL|FL) (?P<game>.+?) (?P<sb>\d+)/(?P<bb>\d+)$")
_NATIVE_LIMIT_TYPES = {"NL": "nl", "PL": "pl", "FL": "fl"}


def _native_family_from_definition(base: str, category: str) -> str:
    """Map an FPDB base/category to the native decoder's family label."""
    if base == "hold":
        return "omaha" if "omaha" in category or category in {"cour_hi", "cour_hilo"} else "holdem"
    if base == "draw" and category in {
        "drawmaha",
        "drawmaha_27",
        "drawmaha_high",
        "drawmadugi",
        "sviten",
    }:
        return "drawmaha"
    if base in {"stud", "draw", "ofc"}:
        return base
    return "unknown"


def _resolve_native_hand_game(
    native_game: dict | None, table: NativeTableInfo, table_id: int, ofc_table_ids: set[int]
) -> tuple[str, str, str, str]:
    """Return ``(family, base, category, limit_type)`` for a hand.

    A per-hand game-change announcement (mixed-game tables) is authoritative over
    the static table-name heuristic and the OFC deal-pattern detector.
    """
    if native_game is not None:
        return native_game["family"], native_game["base"], native_game["category"], native_game["limit_type"]
    family = "ofc" if table_id in ofc_table_ids else table.family
    base, category, limit_type = _native_family_gametype(family)
    definition = swc_game_definition_by_name(table.name)
    if definition.base != "unknown":
        # Public labels refine the broad family (e.g. Badugi vs 2-7 Single
        # Draw). The table name does not identify its betting limit reliably.
        base, category, limit_type = definition.base, definition.category, "unknown"
    if table.limit_type is not None:
        # The descriptor's game signature names the limit outright; the family
        # default above is only a guess from the game (a FL Big O table is
        # still Omaha).
        limit_type = table.limit_type
    return family, base, category, limit_type


def parse_native_game_change(payload: bytes) -> dict | None:
    """Parse a class-26 'Game changes to ...' mixed-game rotation announcement.

    Resolves the announced game label through the SWC public game catalogue.
    Returns ``None`` for any other message or an unrecognised label.
    """
    if len(payload) < 14 or int.from_bytes(payload[:2], "little") != 26:
        return None
    text = payload[14:].split(b"\x00", 1)[0].decode("utf-8", "replace")
    match = _GAME_CHANGE_TEXT.match(text)
    if match is None:
        return None
    definition = swc_game_definition_by_name(match.group("game"))
    if definition.base == "unknown":
        return None
    return {
        "table_id": int.from_bytes(payload[6:10], "little"),
        "game_label": match.group("game"),
        "base": definition.base,
        "category": definition.category,
        "family": _native_family_from_definition(definition.base, definition.category),
        "limit_type": _NATIVE_LIMIT_TYPES.get(match.group("limit"), "unknown"),
        "small_bet": match.group("sb"),
        "big_bet": match.group("bb"),
        "fpdb_supported": definition.fpdb_supported,
        "text": text,
    }


def _collect_native_game_changes(
    messages: list[NativeProtocolMessage], table_infos: dict[int, NativeTableInfo]
) -> dict[tuple[int, int], dict]:
    """Map (table_id, hand_id) to the game the latest class-26 change announced.

    Walks the stream in order, remembering the current game per table, and binds
    it to each hand at that hand's first snapshot. Hands captured before any game
    change (or on tables that never announce one) are left unmapped.
    """
    result: dict[tuple[int, int], dict] = {}
    current: dict[int, dict] = {}
    table_ids = set(table_infos)
    for message in messages:
        change = parse_native_game_change(message.payload)
        if change is not None:
            current[change["table_id"]] = change
            continue
        # An unknown rotation invalidates the previous game for this table.
        # Keeping it would import the next hand under the wrong rules.
        payload = message.payload
        if len(payload) >= 14 and int.from_bytes(payload[:2], "little") == 26:
            label = payload[14:].split(b"\x00", 1)[0].decode("utf-8", "replace")
            if label.startswith("Game changes to "):
                table_id = int.from_bytes(payload[6:10], "little")
                current[table_id] = {
                    "game_label": "unrecognized",
                    "base": "unknown",
                    "category": "unknown",
                    "family": "unknown",
                    "limit_type": "unknown",
                }
                continue
        snapshot = extract_game_state(message, table_ids)
        if snapshot is None:
            continue
        key = (snapshot.table_id, snapshot.hand_id)
        if key not in result and snapshot.table_id in current:
            result[key] = current[snapshot.table_id]
    return result


def parse_native_dealer_return(text: str, *, tournament: bool) -> dict | None:
    """Parse an exact Dealer-chat uncalled-bet return."""
    match = _DEALER_RETURN_TEXT.match(text)
    if match is None:
        return None
    amount_displayed = match.group("amount")
    displayed_decimal = Decimal(amount_displayed.replace(",", ""))
    money_type = "T" if tournament else "R"
    scale = 1 if tournament else 100
    native_decimal = displayed_decimal * scale
    if native_decimal != int(native_decimal):
        return None
    return {
        "player": match.group("name"),
        "amount_native": int(native_decimal),
        "amount_displayed": amount_displayed,
        "money_type": money_type,
        "native_units_per_display_unit": scale,
        "source": "swc_native_dealer_chat",
        "text": text,
    }


def parse_native_ofc_scores(text: str) -> dict | None:
    """Parse exact per-hand or cumulative OFC point scores from Dealer chat."""
    hand_match = _OFC_HAND_RESULT.match(text)
    total_match = _OFC_TOTAL_RESULT.match(text)
    match = hand_match or total_match
    if match is None:
        return None
    scores = {}
    for item in match.group("scores").split(", "):
        name, separator, raw_score = item.rpartition(": ")
        if not separator or not re.fullmatch(r"[+-]?\d+", raw_score):
            return None
        scores[name] = int(raw_score)
    return {
        "kind": "hand" if hand_match else "total",
        **({"hand_number": int(hand_match.group("number"))} if hand_match else {}),
        "scores": scores,
        "source": "swc_native_dealer_chat",
        "text": text,
    }


def parse_native_ofc_payout(text: str) -> dict | None:
    """Parse an exact two-decimal OFC cash payout."""
    match = _OFC_PAYOUT.match(text)
    if match is None:
        return None
    amount_displayed = match.group("amount")
    return {
        "player": match.group("name"),
        "amount_displayed": amount_displayed,
        "amount_native": int(Decimal(amount_displayed) * 100),
        "money_type": "R",
        "native_units_per_display_unit": 100,
        "source": "swc_native_dealer_chat",
        "text": text,
    }


def parse_native_ofc_fantasy_land(text: str) -> dict | None:
    """Parse an explicit OFC fantasy-land transition."""
    match = _OFC_FANTASY_LAND.match(text)
    if match is None:
        return None
    return {
        "player": match.group("name"),
        "button_moved": False,
        "source": "swc_native_dealer_chat",
        "text": text,
    }


def parse_native_ofc_game_complete(text: str) -> dict | None:
    """Parse the explicit OFC session-completion marker."""
    match = _OFC_GAME_COMPLETE.match(text)
    if match is None:
        return None
    return {
        "complete": True,
        "hands_played": int(match.group("hands")),
        "source": "swc_native_dealer_chat",
        "text": text,
    }


def parse_native_ofc_game_start(text: str) -> dict | None:
    """Parse the initial planned OFC session length."""
    match = _OFC_GAME_START.match(text)
    if match is None:
        return None
    return {
        "planned_hands": int(match.group("hands")),
        "source": "swc_native_dealer_chat",
        "text": text,
    }


def _collect_native_dealer_wins(
    messages: list[NativeProtocolMessage], table_infos: dict[int, NativeTableInfo]
) -> dict[tuple[int, int], list[dict]]:
    collections: dict[tuple[int, int], list[dict]] = {}
    current_hand_by_table: dict[int, int] = {}
    table_ids = set(table_infos)
    for message in messages:
        if snapshot := extract_game_state(message, table_ids):
            current_hand_by_table[snapshot.table_id] = snapshot.hand_id
        dealer = extract_dealer_message(message)
        if dealer is None or dealer.table_id not in current_hand_by_table or dealer.table_id not in table_infos:
            continue
        table = table_infos[dealer.table_id]
        collection = parse_native_dealer_win(dealer.text, tournament=table.tournament_id is not None)
        if collection:
            key = (dealer.table_id, current_hand_by_table[dealer.table_id])
            collections.setdefault(key, []).append(collection)
    return collections


def _collect_native_dealer_returns(
    messages: list[NativeProtocolMessage], table_infos: dict[int, NativeTableInfo]
) -> dict[tuple[int, int], list[dict]]:
    returns: dict[tuple[int, int], list[dict]] = {}
    current_hand_by_table: dict[int, int] = {}
    table_ids = set(table_infos)
    for message in messages:
        if snapshot := extract_game_state(message, table_ids):
            current_hand_by_table[snapshot.table_id] = snapshot.hand_id
        dealer = extract_dealer_message(message)
        if dealer is None or dealer.table_id not in current_hand_by_table or dealer.table_id not in table_infos:
            continue
        table = table_infos[dealer.table_id]
        returned = parse_native_dealer_return(dealer.text, tournament=table.tournament_id is not None)
        if returned:
            key = (dealer.table_id, current_hand_by_table[dealer.table_id])
            returns.setdefault(key, []).append(returned)
    return returns


def _collect_native_dealer_events(
    messages: list[NativeProtocolMessage], table_infos: dict[int, NativeTableInfo]
) -> dict[tuple[int, int], list[dict]]:
    events: dict[tuple[int, int], list[dict]] = {}
    current_hand_by_table: dict[int, int] = {}
    table_ids = set(table_infos)
    for message in messages:
        if snapshot := extract_game_state(message, table_ids):
            current_hand_by_table[snapshot.table_id] = snapshot.hand_id
        dealer = extract_dealer_message(message)
        if (
            dealer is None
            or dealer.table_id not in current_hand_by_table
            or dealer.text.startswith("New game started")
            or (dealer.text.startswith("New hand started") and dealer.text != "New hand started")
        ):
            continue
        key = (dealer.table_id, current_hand_by_table[dealer.table_id])
        events.setdefault(key, []).append({"timestamp": dealer.timestamp, "text": dealer.text})
    return events


def _collect_native_ofc_game_starts(
    messages: list[NativeProtocolMessage], table_infos: dict[int, NativeTableInfo]
) -> dict[tuple[int, int], dict]:
    starts = {}
    pending_by_table: dict[int, dict] = {}
    table_ids = set(table_infos)
    for message in messages:
        dealer = extract_dealer_message(message)
        if dealer and dealer.table_id and (start := parse_native_ofc_game_start(dealer.text)):
            pending_by_table[dealer.table_id] = start
        snapshot = extract_game_state(message, table_ids)
        if snapshot and snapshot.table_id in pending_by_table:
            starts[(snapshot.table_id, snapshot.hand_id)] = pending_by_table.pop(snapshot.table_id)
    return starts


def _merge_native_collections(type_15_events: list[NativeCollectionEvent], dealer_events: list[dict]) -> list[dict]:
    """Prefer type-15 settlements and supplement them with deduplicated Dealer chat."""
    collections = []
    keys = set()
    for event in type_15_events:
        key = (event.player_name, event.amount_native)
        if key in keys:
            continue
        keys.add(key)
        collections.append(
            {
                "player": event.player_name,
                "seat_idx": None,
                "player_index": event.player_index,
                "amount_native": event.amount_native,
                "amount_displayed": event.amount_displayed,
                "money_type": event.money_type,
                "native_units_per_display_unit": event.native_units_per_display_unit,
                "source": "swc_native_type_15",
                "text": event.text,
            }
        )
    for collection in dealer_events:
        key = (collection["player"], collection["amount_native"])
        if key not in keys:
            keys.add(key)
            collections.append(collection)
    return collections


def extract_table_info(message: NativeProtocolMessage) -> NativeTableInfo | None:
    """The table a descriptor names, from a class-34 or a class-31 message.

    Class 34 is what the room sends when a table window opens. A tournament
    table the room seats the player at can arrive with only a class-31
    descriptor instead (#829); without reading it the table had no entry in the
    table map, ``extract_game_state`` kept none of its snapshots, and every hand
    played there was dropped without a word.
    """
    payload = message.payload
    if len(payload) < 18:
        return None
    message_class = int.from_bytes(payload[:2], "little")
    if message_class == 31:
        return _extract_tournament_table_info(payload)
    if message_class != 34:
        return None
    name_size = int.from_bytes(payload[16:18], "little")
    if name_size == 0 or 18 + name_size > len(payload):
        return None
    name = payload[18 : 18 + name_size].decode("utf-8", "replace")
    tournament_value = int.from_bytes(payload[11:15], "little")
    trailer = payload[18 + name_size : 18 + name_size + 16]
    return _native_table_info(
        payload,
        table_id=int.from_bytes(payload[6:10], "little"),
        name=name,
        tournament_id=tournament_value or None,
        trailer=trailer,
    )


def _extract_tournament_table_info(payload: bytes) -> NativeTableInfo | None:
    """Read the class-31 descriptor of a tournament table.

    Layout, from the capture of a 7-Card Stud freeroll whose table never got a
    class-34 descriptor: the tournament id at offset 6, four zero bytes, the
    table id at 14, ``01``, the tournament id again at 19, one byte, the name's
    length (u16) at 24 and the name from 26, then the same trailer a class-34
    descriptor carries. The two copies of the tournament id have to agree, so a
    message of this class shaped differently yields nothing.
    """
    if len(payload) < 26:
        return None
    tournament_id = int.from_bytes(payload[6:10], "little")
    table_id = int.from_bytes(payload[14:18], "little")
    if not tournament_id or not table_id or payload[19:23] != payload[6:10]:
        return None
    name_size = int.from_bytes(payload[24:26], "little")
    if name_size == 0 or 26 + name_size > len(payload):
        return None
    name = payload[26 : 26 + name_size].decode("utf-8", "replace")
    trailer = payload[26 + name_size : 26 + name_size + 16]
    return _native_table_info(payload, table_id=table_id, name=name, tournament_id=tournament_id, trailer=trailer)


def _native_table_info(
    payload: bytes, *, table_id: int, name: str, tournament_id: int | None, trailer: bytes
) -> NativeTableInfo:
    searchable = f"{name} " + " ".join(value.decode("utf-8", "replace") for value in _PRINTABLE.findall(payload))
    signature = _native_table_signature(trailer)
    return NativeTableInfo(
        table_id=table_id,
        name=name,
        tournament_id=tournament_id,
        family=_native_table_family(name, searchable, trailer),
        max_seats=signature[2] if signature else None,
        limit_type=signature[0] if signature else None,
    )


#: The highest seat the room addresses; parse_native_outbound_seat_request
#: rejects anything above it, so a capacity beyond this is a misread trailer.
_MAX_NATIVE_SEATS = 10

#: First letter of a descriptor's game signature: the betting limit. Read from
#: the lobby, which lists every table with this signature: ``F`` on Stud-8 and
#: 2-7 Triple Draw, ``P`` on the PLO tables, ``U`` on NL Hold'em and 2-7 Single
#: Draw.
_NATIVE_SIGNATURE_LIMITS = {ord("F"): "fl", ord("P"): "pl", ord("U"): "nl"}

#: The byte after the seat count: ``12`` on a cash (``R``ing) table, ``00`` on a
#: ``T``ournament table.
_NATIVE_SIGNATURE_KIND_MARKERS = {ord("R"): 18, ord("T"): 0}


def _native_table_signature(trailer: bytes) -> tuple[str, str, int] | None:
    """``(limit_type, kind, max_seats)`` from the fixed block after a table's name.

    The trailer is a small fixed structure: three bytes, then a two-byte game
    signature (limit letter, then ``R`` for a cash table or ``T`` for a
    tournament one), then ``03``, then the seat capacity, then a marker byte that
    depends on the kind. Read only when those neighbours are where they should
    be, so a descriptor shaped differently yields nothing rather than a
    plausible-looking wrong number.

    Confirmed against the room's own hand histories for every cash table in the
    development capture: table 24812 reads 9 and is written ``9-max``, tables
    299657213 and 299672838 read 8 and are written ``8-max``. The 7-Card Stud
    freeroll reads ``FT`` and 6 seats, and deals at most six players.
    """
    if len(trailer) < 8 or trailer[5] != 3:
        return None
    limit_type = _NATIVE_SIGNATURE_LIMITS.get(trailer[3])
    if limit_type is None or _NATIVE_SIGNATURE_KIND_MARKERS.get(trailer[4]) != trailer[7]:
        return None
    seats = trailer[6]
    if not 2 <= seats <= _MAX_NATIVE_SEATS:
        return None
    return limit_type, "tour" if trailer[4] == ord("T") else "ring", seats


def _native_table_max_seats(trailer: bytes) -> int | None:
    """The table's seat capacity, when its game signature can be read."""
    signature = _native_table_signature(trailer)
    return signature[2] if signature else None


def _native_table_max_seats_for_hand(table: NativeTableInfo, players: list[dict]) -> int:
    """How many seats this table has, never fewer than the seats it dealt into.

    ``seat_idx`` is the physical seat, not a position among the occupants: the
    capture's two-handed hands sit in seats 5 and 7 of an 8-max table. Counting
    the players instead recorded those hands as 2-max, and the HUD then built
    two seat windows for players it had placed in the fifth and the seventh.

    The room's own capacity is used when the descriptor carried it; it still has
    to cover the seats actually dealt into, because a capacity that contradicts
    the hand is the one of the two that was decoded rather than observed.
    """
    occupied = [player["seat_idx"] + 1 for player in players if isinstance(player.get("seat_idx"), int)]
    return max(table.max_seats or 0, len(players), *occupied) if occupied else max(table.max_seats or 0, len(players))


def _native_table_family(name: str, searchable: str, trailer: bytes) -> str:
    """Classify a native table name before applying generic trailer signatures."""
    lowered = searchable.lower()
    # SWC lists these as Drawmaha variants. Their Omaha board + draw structure
    # belongs to this family; _resolve_native_hand_game preserves Drawmadugi's
    # Badugi subtype so it cannot be mislabeled as 2-7 Drawmaha.
    if any(token in lowered for token in ("drawmadugi", "drawmagi", "drawmaha", "sviten")):
        return "drawmaha"
    if "ofc" in lowered or "chinese" in lowered:
        return "ofc"
    if any(token in lowered for token in ("plo", "omaha", "courchevel", "big o")):
        return "omaha"
    if any(
        token in lowered
        for token in (
            "single draw",
            "triple draw",
            "2-7",
            "deuce to seven",
            "5-card draw",
            "5 card draw",
            "badugi",
            "badacey",
            "badeucy",
        )
    ):
        return "draw"
    if "hold'em" in lowered or "holdem" in lowered:
        return "holdem"
    if "stud" in lowered or "razz" in lowered:
        return "stud"
    if b"UR" in trailer and "plo" not in name.lower():
        # Observed native cash-table signature for NL Hold'em. PLO tables use
        # PR here; keep unobserved signatures unknown rather than generalizing.
        return "holdem"
    if "draw" in lowered:
        return "draw"
    return "unknown"


def decode_native_amount(data: bytes, offset: int) -> tuple[int, int] | None:
    """Decode one native amount: ``(value, size)``, or None.

    SwC writes money -- seat funds, the type-23 roster's stacks, the amount of a
    type-4/7/9/10/12 animation -- in one of two forms, never as a plain
    little-endian integer. An amount under 32 is one byte. Anything larger sets
    0x40 in the first byte, which keeps the low five bits, and the next two
    bytes hold the rest: 1500 tournament chips are ``5c 2e 00``
    (28 + 46 * 32), which a plain three-byte read took for 11868, and a 40-chip
    bet is ``48 01 00``. Amounts under 32 read the same either way -- which is
    why the misreading only surfaced on a bet of 32 or more, as the next byte
    taken for the seat, or as a jump of 224 in a stack whenever its low group
    borrowed. A first byte with 0x20 or 0x80 set has not been observed and is
    refused rather than guessed.
    """
    if offset >= len(data):
        return None
    first = data[offset]
    if first & 0xA0:
        return None
    if not first & 0x40:
        return first, 1
    if offset + 3 > len(data):
        return None
    return (first & 0x1F) | (int.from_bytes(data[offset + 1 : offset + 3], "little") << 5), 3


#: Offset of the seat count in a class-22 game state, after the message class
#: (2), a sequence number (4), four reserved bytes, a flag and the two-letter
#: game code (``SF`` 7-Card Stud fixed-limit, ``OP`` Omaha pot-limit, ...).
_NATIVE_SEAT_COUNT_OFFSET = 13
#: A seat state block: ``01 <flags> <8x> 00 <status> 00 00 00 00 <funds> ...``.
_NATIVE_SEAT_STATUS_OFFSET = 4
_NATIVE_SEAT_FUNDS_OFFSET = 9
_NATIVE_RECORD_END = b"\xf0\xbf"


def _skip_native_seat_labels(payload: bytes, cursor: int, end: int) -> int | None:
    """Skip the showdown hand labels a record may carry after its end marker."""
    while cursor < end and payload[cursor] not in (0, 1):
        size = int.from_bytes(payload[cursor : cursor + 2], "little")
        label = payload[cursor + 2 : cursor + 2 + size]
        if not 2 <= size <= 64 or len(label) != size or not all(32 <= byte <= 126 for byte in label):
            return None
        cursor += 2 + size
    return cursor


def _walk_native_seats(payload: bytes, records: list[tuple[int, int]], end: int) -> list[tuple[int, int, int]] | None:
    """Place each player record in its seat: ``(seat_idx, block_start, block_end)`` per record.

    After the header comes one entry per seat. An empty seat is a single 00. An
    occupied seat is 01, then the seat's state block -- flags, the active bit,
    funds, cards -- then the player's identity record, which ends with f0 bf
    (and, at a showdown, the hand's label). The state block therefore *precedes*
    the name it belongs to. Reading the block after a name, as the record parser
    used to, handed every player the funds, active flag and cards of the player
    in the next seat; that is the contradiction #829 recorded between the
    snapshots and the Dealer chat. The walk is checked on 1755 snapshots of a
    real session: every seat it assigns agrees with the ``<nick s="N">`` the
    room's own table messages carry, and with every seat the Hold'em evidence
    had already proven.

    ``records`` are ``(record_start, name_end)`` in payload order. None when the
    layout does not fit, so that nothing is attributed from a guess.
    """
    if len(payload) <= _NATIVE_SEAT_COUNT_OFFSET or not records:
        return None
    seat_count = payload[_NATIVE_SEAT_COUNT_OFFSET]
    if not 2 <= seat_count <= 10:
        return None
    placed: list[tuple[int, int, int]] = []
    cursor: int | None = _NATIVE_SEAT_COUNT_OFFSET + 1
    seat = 0
    while seat < seat_count and len(placed) < len(records):
        if cursor is None or cursor >= end or payload[cursor] not in (0, 1):
            return None
        if payload[cursor] == 1:
            following = records[len(placed) + 1][0] if len(placed) + 1 < len(records) else None
            block_start = cursor
            cursor = _native_occupied_seat_end(payload, cursor, records[len(placed)], following, end)
            placed.append((seat, block_start, records[len(placed)][0]))
        else:
            cursor += 1
        seat += 1
    return placed if cursor is not None and len(placed) == len(records) else None


def _native_occupied_seat_end(
    payload: bytes, block_start: int, record: tuple[int, int], following_start: int | None, end: int
) -> int | None:
    """Where the next seat entry begins after one occupied seat, or None if it does not fit."""
    record_start, name_end = record
    # The record taken must be the one this block leads to: an unparsed record
    # in between would end (f0 bf) before it, and seat the next player in its
    # place.
    if (
        record_start <= block_start + _NATIVE_SEAT_FUNDS_OFFSET
        or payload.find(_NATIVE_RECORD_END, block_start, record_start) != -1
        or not payload[block_start + 2] & 0x80
    ):
        return None
    record_end = payload.find(_NATIVE_RECORD_END, name_end, end)
    if record_end < 0 or (following_start is not None and record_end > following_start):
        return None
    return _skip_native_seat_labels(payload, record_end + len(_NATIVE_RECORD_END), end)


def _extract_player_identities(payload: bytes, end: int) -> tuple[NativePlayerIdentity, ...]:
    """Read the player records and, when the seat array decodes, their seat state.

    Names are found by shape (a length-prefixed printable name followed by two
    zero bytes); the seat each sits in, and the funds, status and cards of that
    seat, come from ``_walk_native_seats``. When the walk does not fit, the
    names are still returned, with no seat and no state: a record read from the
    neighbouring seat is worse than none.
    """
    candidates: list[tuple[int, int, int, str]] = []
    seen_ids = set()
    for name_offset in range(6, end):
        name_size = int.from_bytes(payload[name_offset - 2 : name_offset], "little")
        # SwC screen names are at least two characters. Requiring that lower
        # bound also prevents a one-byte card/action value from looking like a
        # length-prefixed name inside the variable record suffix.
        if not 2 <= name_size <= 32 or name_offset + name_size > end:
            continue
        encoded_name = payload[name_offset : name_offset + name_size]
        try:
            name = encoded_name.decode("utf-8")
        except UnicodeDecodeError:
            continue
        name_end = name_offset + name_size
        if (
            not name.isprintable()
            or any(character.isspace() for character in name)
            or name == "RESERVED"
            or payload[name_end : name_end + 2] != b"\0\0"
        ):
            continue
        player_id = int.from_bytes(payload[name_offset - 6 : name_offset - 2], "little")
        if player_id == 0 or player_id in seen_ids:
            continue
        candidates.append((name_offset - 6, name_end, player_id, name))
        seen_ids.add(player_id)
    seats = _walk_native_seats(payload, [(start, name_end) for start, name_end, _, _ in candidates], end)
    if seats is None:
        return tuple(NativePlayerIdentity(player_id, name) for _, _, player_id, name in candidates)
    players = []
    for (_, _, player_id, name), (seat_idx, block_start, block_end) in zip(candidates, seats, strict=True):
        native_status = payload[block_start + _NATIVE_SEAT_STATUS_OFFSET]
        funds = decode_native_amount(payload[:block_end], block_start + _NATIVE_SEAT_FUNDS_OFFSET)
        players.append(
            NativePlayerIdentity(
                player_id,
                name,
                stack_units=funds[0] if funds is not None else None,
                is_active=bool(native_status & 0x40),
                native_status=native_status,
                seat_idx=seat_idx,
                state_block=payload[block_start:block_end],
            )
        )
    return tuple(players)


def extract_game_state(message: NativeProtocolMessage, table_ids: set[int]) -> NativeGameStateSnapshot | None:
    """Extract only fields confirmed across captured SwC state messages."""
    payload = message.payload
    if len(payload) < 16 or int.from_bytes(payload[:2], "little") != 22:
        return None
    for table_id in table_ids:
        table_offset = payload.find(table_id.to_bytes(4, "little"), 4)
        if table_offset < 4 or len(payload) <= table_offset + 9:
            continue
        return NativeGameStateSnapshot(
            captured_at=message.captured_at,
            table_id=table_id,
            hand_id=int.from_bytes(payload[table_offset - 4 : table_offset], "little"),
            round_number=payload[table_offset + 9],
            players=_extract_player_identities(payload, table_offset - 4),
            raw_payload=payload,
            peer_port=message.peer_port,
        )
    return None


def _skip_native_board_hand_evaluations(payload: bytes, cursor: int, end: int) -> int:
    """Skip showdown hand labels between the native board marker and cards."""
    while cursor + 2 < end:
        strlen = int.from_bytes(payload[cursor : cursor + 2], "little")
        candidate_end = cursor + 2 + strlen
        candidate = payload[cursor + 2 : candidate_end]
        if not 4 <= strlen <= 64 or candidate_end > end or not all(32 <= byte <= 126 for byte in candidate):
            break
        cursor = candidate_end
    return cursor


def _native_card_block(payload: bytes, count_offset: int, end: int) -> tuple[str, ...] | None:
    """Decode one count-prefixed native board, if it fits before the footer."""
    count = payload[count_offset]
    card_end = count_offset + 1 + count
    if count not in (3, 4, 5) or card_end > end:
        return None
    card_ids = payload[count_offset + 1 : card_end]
    if not all(card_id <= 51 for card_id in card_ids) or len(set(card_ids)) != count:
        return None
    return tuple(card_id_to_str(card_id) for card_id in card_ids)


def _native_board_candidate(payload: bytes, count_offset: int, table_offset: int) -> tuple[tuple[str, ...], ...] | None:
    """Decode the one- or two-board block at a candidate count byte."""
    first_board = _native_card_block(payload, count_offset, table_offset)
    if first_board is None:
        return None

    first_end = count_offset + 1 + len(first_board)
    second_board = _native_card_block(payload, first_end, table_offset) if first_end < table_offset else None
    end_boards = first_end + (1 + len(second_board) if second_board else 0)
    if not 8 <= table_offset - end_boards <= 22:
        return None
    return (first_board, second_board) if second_board else (first_board,)


def _native_unannounced_game_evidence(snapshots: list[NativeGameStateSnapshot], steps: list[dict]) -> dict:
    """Report observed board and shown-card shapes without assigning game rules.

    A generic table name or a later rotation cannot establish the game for an
    earlier hand. Only a show event plus a non-overlapping board is counted.
    """
    board_sizes: set[int] = set()
    shown_counts: set[int] = set()
    shown_seats = {
        event["native_index"]
        for step in steps
        for event in step["native_events"]
        if event["type_code"] == 9 and event["action_code"] == 10
    }
    for snapshot in snapshots:
        boards = extract_native_boards(snapshot, "omaha")
        if len(boards) != 1 or len(boards[0]) not in {3, 4, 5}:
            continue
        board = set(boards[0])
        board_sizes.add(len(board))
        for player in snapshot.players:
            if player.seat_idx not in shown_seats:
                continue
            cards = native_seat_cards(player.state_block)
            if not cards or not 2 <= len(cards) <= 6 or len(set(cards)) != len(cards) or any(c > 51 for c in cards):
                continue
            if not board.intersection(card_id_to_str(c) for c in cards):
                shown_counts.add(len(cards))
    return {"board_candidate_sizes": sorted(board_sizes), "shown_card_counts": sorted(shown_counts)}


def extract_native_boards(snapshot: NativeGameStateSnapshot, family: str) -> tuple[tuple[str, ...], ...]:
    """Extract confirmed Hold'em/Omaha board(s) stored before the table footer.

    Supports single-board runouts, double-board bomb pots, and run-it-twice runs.
    """
    if family not in {"holdem", "omaha"} or snapshot.round_number < 2:
        return ()
    table_offset = snapshot.raw_payload.find(snapshot.table_id.to_bytes(4, "little"), 4)
    if table_offset < 0:
        return ()
    marker = snapshot.raw_payload.rfind(b"\xf0\xbf", 0, table_offset)
    if marker < 0:
        return ()

    payload = snapshot.raw_payload
    cursor = _skip_native_board_hand_evaluations(payload, marker + 2, table_offset)

    for count_off in range(cursor, min(cursor + 6, table_offset)):
        if candidate := _native_board_candidate(payload, count_off, table_offset):
            return candidate

    return ()


def extract_native_board(snapshot: NativeGameStateSnapshot, family: str) -> tuple[str, ...]:
    """Extract the primary confirmed Hold'em/Omaha board stored before the table footer."""
    boards = extract_native_boards(snapshot, family)
    return boards[0] if boards else ()


def merge_native_boards(
    board_lists: list[tuple[tuple[str, ...], ...]],
) -> tuple[tuple[str, ...], ...]:
    """Merge per-snapshot board extractions into the most complete board set.

    Each board of a multi-board hand (double-board bomb pot, run-it-twice) is
    board *n* in every snapshot that carried it, growing as the runout is dealt.
    Taking, per board index, the longest extraction seen across all snapshots
    yields a board set at least as complete as any single one -- the previous
    ``max`` by (board count, total cards) picked one snapshot wholesale, so a
    final snapshot in which the second board was still short made the whole
    hand lose both boards, and with them the ``Boards``-table repair that is
    the only source of the second board the text history never writes.
    """
    merged: list[tuple[str, ...]] = []
    for boards in board_lists:
        for index, board in enumerate(boards):
            if index == len(merged):
                merged.append(board)
            elif len(board) > len(merged[index]):
                merged[index] = board
    return tuple(merged)


def _parse_type_10_event(payload: bytes, cursor: int) -> tuple[int, str | None]:
    """Return the end and optional mnemonic for an observed type-10 event."""
    if cursor + 8 > len(payload) or payload[cursor + 4 : cursor + 6] != b"\0" * 2:
        return cursor + 14, None
    mnemonic_size = int.from_bytes(payload[cursor + 6 : cursor + 8], "little")
    candidate_end = cursor + 18 + mnemonic_size
    if (
        mnemonic_size == 0
        or candidate_end > len(payload)
        or payload[cursor + 8 + mnemonic_size : candidate_end] != b"\0" * 10
    ):
        return cursor + 14, None
    mnemonic = payload[cursor + 8 : cursor + 8 + mnemonic_size].decode("ascii", "replace")
    return candidate_end, mnemonic


def _parse_type_15_event(payload: bytes, cursor: int) -> tuple[int, str] | None:
    if cursor + 6 > len(payload):
        return None
    message_size = int.from_bytes(payload[cursor + 4 : cursor + 6], "little")
    event_end = cursor + 6 + message_size
    if event_end > len(payload):
        return None
    return event_end, payload[cursor + 6 : event_end].decode("utf-8", "replace")


def _native_animation_event_end(
    payload: bytes, cursor: int, type_code: int, amount_size: int
) -> tuple[int, str | None, str | None] | None:
    """Where one animation event ends, with its table message or card mnemonic, or None."""
    if type_code == 15:
        parsed = _parse_type_15_event(payload, cursor)
        return None if parsed is None else (parsed[0], parsed[1], None)
    if type_code == 10:
        # Observed showdown-card event: two empty 16-bit strings, one
        # length-prefixed card mnemonic, then four empty 16-bit strings.
        # Empty type-10 animations also occur in the legacy 12-byte form.
        event_end, card_mnemonic = _parse_type_10_event(payload, cursor)
        return event_end, None, card_mnemonic
    seat_end = cursor + 2 + amount_size + 1
    if type_code in _SHORT_ANIMATION_EVENTS:
        return seat_end, None, None
    if type_code not in _LABELLED_ANIMATION_EVENTS:
        return None
    label_size = int.from_bytes(payload[seat_end : seat_end + 2], "little")
    event_end = seat_end + 2 + label_size + _LABELLED_ANIMATION_EVENT_TAIL
    if label_size > 64 or event_end > len(payload):
        return None
    return event_end, None, None


def _parse_animation_event_list(
    payload: bytes, offset: int
) -> tuple[tuple[int, int, int, int, bytes, str | None, str | None], ...] | None:
    if offset + 2 > len(payload):
        return None
    event_count = int.from_bytes(payload[offset : offset + 2], "little")
    if event_count > 64:
        return None

    cursor = offset + 2
    events = []
    for _ in range(event_count):
        if cursor + 4 > len(payload):
            return None
        type_code = payload[cursor]
        action_code = payload[cursor + 1]
        # The amount is one or three bytes and the seat follows it: a bet of 40
        # is ``48 01 00`` then the seat, which a one-byte read took for 72 chips
        # from seat 1 (decode_native_amount).
        amount = decode_native_amount(payload, cursor + 2)
        if amount is None or cursor + 2 + amount[1] >= len(payload):
            return None
        funds = amount[0]
        seat_idx = payload[cursor + 2 + amount[1]]
        event_start = cursor
        parsed = _native_animation_event_end(payload, cursor, type_code, amount[1])
        if parsed is None:
            return None
        cursor, table_message, card_mnemonic = parsed
        events.append(
            (type_code, action_code, funds, seat_idx, payload[event_start:cursor], table_message, card_mnemonic)
        )

    trailing = payload[cursor:]
    if trailing and (len(trailing) > 8 or len(trailing) % 2 or any(trailing)):
        return None
    return tuple(events)


def extract_native_animation_events(
    message: NativeProtocolMessage, table_ids: set[int]
) -> tuple[NativeAnimationEvent, ...]:
    """Extract observed native CAnimationEvent records from a game-state message.

    These are intentionally exposed as native evidence. Type 9 appears to carry
    action-like data, but player/amount semantics are not promoted to FPDB
    actions until they are fully correlated.
    """
    snapshot = extract_game_state(message, table_ids)
    if snapshot is None:
        return ()
    table_offset = snapshot.raw_payload.find(snapshot.table_id.to_bytes(4, "little"), 4)
    if table_offset < 0:
        return ()

    for offset in range(table_offset + 10, len(snapshot.raw_payload)):
        raw_events = _parse_animation_event_list(snapshot.raw_payload, offset)
        if not raw_events:
            continue
        return tuple(
            NativeAnimationEvent(
                table_id=snapshot.table_id,
                hand_id=snapshot.hand_id,
                round_number=snapshot.round_number,
                event_index=index,
                type_code=type_code,
                action_code=action_code,
                funds=funds,
                seat_idx=seat_idx,
                raw_payload=raw_payload,
                table_message=table_message,
                card_mnemonic=card_mnemonic,
            )
            for index, (
                type_code,
                action_code,
                funds,
                seat_idx,
                raw_payload,
                table_message,
                card_mnemonic,
            ) in enumerate(raw_events)
        )
    # A still-unknown animation can make the enclosing list undecodable.
    # Preserve one standalone type-9 action only when its observed shape is
    # exact and unique after the table header.
    isolated = []
    payload = snapshot.raw_payload
    for offset in range(table_offset + 10, len(payload) - 11):
        amount = (
            decode_native_amount(payload, offset + 2)
            if payload[offset] == 9 and 1 <= payload[offset + 1] <= 26
            else None
        )
        if amount is None:
            continue
        seat_offset = offset + 2 + amount[1]
        # An unlabelled action: the seat, an empty label and the six-byte tail.
        event_end = seat_offset + 1 + 2 + _LABELLED_ANIMATION_EVENT_TAIL
        if event_end <= len(payload) and payload[seat_offset] <= 10 and not any(payload[seat_offset + 1 : event_end]):
            isolated.append((payload[offset:event_end], amount[0], payload[seat_offset]))
    if len(isolated) != 1:
        return ()
    raw, funds, seat_idx = isolated[0]
    return (
        NativeAnimationEvent(
            table_id=snapshot.table_id,
            hand_id=snapshot.hand_id,
            round_number=snapshot.round_number,
            event_index=0,
            type_code=9,
            action_code=raw[1],
            funds=funds,
            seat_idx=seat_idx,
            raw_payload=raw,
        ),
    )


def _extract_evaluated_cards(message: NativeProtocolMessage, table_ids: set[int]) -> set[tuple[str, ...]]:
    evaluated = set()
    for event in extract_native_animation_events(message, table_ids):
        if event.card_mnemonic and (cards := parse_native_card_mnemonic(event.card_mnemonic)):
            evaluated.add(cards)
    return evaluated


def _observed_ofc_table_ids(messages: list[NativeProtocolMessage]) -> set[int]:
    table_ids = set()
    for message in messages:
        dealer = extract_dealer_message(message)
        if (
            dealer
            and dealer.table_id
            and any(marker in dealer.text.lower() for marker in ("fantasy land", "hand #", "total -"))
        ):
            table_ids.add(dealer.table_id)
    return table_ids


def classify_native_ofc_deal_pattern(*, has_initial_five: bool, has_later_three: bool) -> str:
    """Name only the observed five-then-three Pineapple deal pattern."""
    return "pineapple" if has_initial_five and has_later_three else "unresolved"


def _observed_ofc_variants(
    messages: list[NativeProtocolMessage], table_ids: set[int], ofc_table_ids: set[int]
) -> dict[int, str]:
    patterns = {table_id: {"initial": False, "later": False} for table_id in ofc_table_ids}
    for message in messages:
        snapshot = extract_game_state(message, table_ids)
        if snapshot is None or snapshot.table_id not in patterns:
            continue
        deal_counts = Counter(
            event.seat_idx for event in extract_native_animation_events(message, table_ids) if event.type_code == 1
        )
        patterns[snapshot.table_id]["initial"] |= snapshot.round_number == 0 and 5 in deal_counts.values()
        patterns[snapshot.table_id]["later"] |= snapshot.round_number in {1, 2, 3, 4} and 3 in deal_counts.values()
    return {
        table_id: classify_native_ofc_deal_pattern(
            has_initial_five=pattern["initial"], has_later_three=pattern["later"]
        )
        for table_id, pattern in patterns.items()
    }


def extract_native_collections(
    message: NativeProtocolMessage, table_ids: set[int]
) -> tuple[NativeCollectionEvent, ...]:
    """Extract explicit type-15 winner events and their unscaled amount."""
    events = []
    for animation in extract_native_animation_events(message, table_ids):
        if animation.type_code != 15 or animation.table_message is None:
            continue
        match = _NATIVE_WIN_TEXT.search(animation.table_message)
        if match is None or int(match.group("seat")) != animation.seat_idx:
            continue
        amount_native = int(match.group("amount"))
        amount_displayed = match.group("displayed")
        displayed_decimal = Decimal(amount_displayed)
        scale = Decimal(amount_native) / displayed_decimal if displayed_decimal else None
        events.append(
            NativeCollectionEvent(
                table_id=animation.table_id,
                hand_id=animation.hand_id,
                player_index=animation.seat_idx,
                player_name=html.unescape(match.group("name")),
                amount_native=amount_native,
                amount_displayed=amount_displayed,
                money_type=match.group("money_type"),
                native_units_per_display_unit=int(scale) if scale is not None and scale == int(scale) else None,
                text=html.unescape(_TAG.sub("", animation.table_message)).strip(),
            )
        )
    return tuple(events)


def diff_game_states(
    previous: NativeGameStateSnapshot, current: NativeGameStateSnapshot
) -> tuple[NativeStackTransition, ...]:
    """Return exact observed stack changes; do not infer poker actions."""
    if (previous.table_id, previous.hand_id) != (current.table_id, current.hand_id):
        return ()
    old_players = {player.player_id: player for player in previous.players}
    transitions = []
    for player in current.players:
        old_player = old_players.get(player.player_id)
        if (
            old_player is None
            or old_player.stack_units is None
            or player.stack_units is None
            or old_player.stack_units == player.stack_units
        ):
            continue
        transitions.append(
            NativeStackTransition(
                table_id=current.table_id,
                hand_id=current.hand_id,
                round_number=current.round_number,
                player_id=player.player_id,
                player_name=player.name,
                previous_stack=old_player.stack_units,
                current_stack=player.stack_units,
            )
        )
    return tuple(transitions)


def infer_native_seat_evidence(
    _messages: list[NativeProtocolMessage], _table_ids: set[int]
) -> dict[tuple[int, int, int], NativeSeatEvidence]:
    """Return no player/action mapping until a native player index is decoded."""
    return {}


def match_native_return_seat_evidence(
    table_id: int,
    hand_id: int,
    events: list[NativeAnimationEvent],
    players: tuple[NativePlayerIdentity, ...],
    returned: list[dict],
) -> dict[tuple[int, int, int], NativeSeatEvidence]:
    """Anchor a cash player to one uniquely matching returned bet."""
    identities = {player.name: player.player_id for player in players}
    evidence = {}
    for item in returned:
        if item["money_type"] != "R" or item["player"] not in identities:
            continue
        bets = [event for event in events if event.type_code == 9 and event.action_code == 8]
        if not bets or bets[-1].funds != item["amount_native"]:
            continue
        native_index = bets[-1].seat_idx
        key = (table_id, hand_id, native_index)
        evidence[key] = NativeSeatEvidence(
            table_id,
            hand_id,
            native_index,
            identities[item["player"]],
            item["player"],
            "unique_returned_cash_bet",
        )
    return evidence


def match_native_foldout_winner_seat_evidence(
    table_id: int,
    hand_id: int,
    family: str,
    events: list[NativeAnimationEvent],
    players: tuple[NativePlayerIdentity, ...],
    collections: list[dict],
) -> dict[tuple[int, int, int], NativeSeatEvidence]:
    """Anchor a sole non-folded dealt index to an explicit no-show winner."""
    expected_by_family = {"holdem": 2, "omaha": 4, "drawmaha": 5}
    if family not in expected_by_family or len(collections) != 1:
        return {}
    collection = collections[0]
    if "doesn't show cards" not in collection["text"]:
        return {}
    expected_cards = expected_by_family[family]
    dealt_counts = Counter(event.seat_idx for event in events if event.type_code == 1)
    if not dealt_counts or any(count != expected_cards for count in dealt_counts.values()):
        return {}
    folded = {event.seat_idx for event in events if event.type_code == 9 and event.action_code == 1}
    remaining = dealt_counts.keys() - folded
    identities = {player.name: player.player_id for player in players}
    if len(remaining) != 1 or collection["player"] not in identities:
        return {}
    native_index = next(iter(remaining))
    key = (table_id, hand_id, native_index)
    return {
        key: NativeSeatEvidence(
            table_id,
            hand_id,
            native_index,
            identities[collection["player"]],
            collection["player"],
            "unique_non_folded_no_show_winner",
        )
    }


def match_native_outbound_seat_evidence(
    table_id: int,
    hand_id: int,
    actions: list[dict],
    players: tuple[NativePlayerIdentity, ...],
) -> dict[tuple[int, int, int], NativeSeatEvidence]:
    """Anchor the local player to the server index echoed for a confirmed command."""
    players_by_name = {player.name: player for player in players}
    result: dict[tuple[int, int, int], NativeSeatEvidence] = {}
    for action in actions:
        player_name = action.get("player")
        if not isinstance(player_name, str):
            continue
        player = players_by_name.get(player_name)
        seat_idx = action.get("server_native_index")
        if player is None or seat_idx is None:
            continue
        key = (table_id, hand_id, seat_idx)
        candidate = NativeSeatEvidence(
            table_id,
            hand_id,
            seat_idx,
            player.player_id,
            player.name,
            "confirmed_outbound_action_echo",
        )
        existing = result.get(key)
        if existing is None or existing.player_id == candidate.player_id:
            result[key] = candidate
        else:
            result.pop(key)
    return _retain_bijective_native_seat_evidence(result)


def _build_normalized_native_seat_evidence(
    grouped: dict[tuple[int, int], list[NativeGameStateSnapshot]],
    table_infos: dict[int, NativeTableInfo],
    game_changes_by_hand: dict[tuple[int, int], dict],
    type_15_by_hand: dict[tuple[int, int], list[NativeCollectionEvent]],
    dealer_collections_by_hand: dict[tuple[int, int], list[dict]],
    dealer_returns_by_hand: dict[tuple[int, int], list[dict]],
    outbound_actions_by_hand: dict[tuple[int, int], list[dict]],
) -> dict[tuple[int, int, int], NativeSeatEvidence]:
    evidence: dict[tuple[int, int, int], NativeSeatEvidence] = {}
    table_ids = set(table_infos)
    rosters: dict[tuple[int, int], set[int]] = {}
    player_names: dict[tuple[int, int], dict[int, str]] = {}
    dealt_seats: dict[tuple[int, int], set[int]] = {}
    hand_order: dict[int, list[int]] = {}
    for (table_id, hand_id), snapshots in grouped.items():
        events = [
            event
            for snapshot in snapshots
            for event in extract_native_animation_events(
                NativeProtocolMessage(snapshot.captured_at, snapshot.raw_payload, snapshot.peer_port), table_ids
            )
        ]
        players = tuple({player.player_id: player for snapshot in snapshots for player in snapshot.players}.values())
        rosters[(table_id, hand_id)] = {player.player_id for player in players}
        player_names[(table_id, hand_id)] = {player.player_id: player.name for player in players}
        dealt_seats[(table_id, hand_id)] = {event.seat_idx for event in events if event.type_code == 1}
        hand_order.setdefault(table_id, []).append(hand_id)
        collections = _merge_native_collections(
            type_15_by_hand.get((table_id, hand_id), []),
            dealer_collections_by_hand.get((table_id, hand_id), []),
        )
        candidate_groups = (
            match_native_outbound_seat_evidence(
                table_id,
                hand_id,
                outbound_actions_by_hand.get((table_id, hand_id), []),
                players,
            ),
            match_native_return_seat_evidence(
                table_id, hand_id, events, players, dealer_returns_by_hand.get((table_id, hand_id), [])
            ),
            match_native_foldout_winner_seat_evidence(
                table_id,
                hand_id,
                game_changes_by_hand.get((table_id, hand_id), {}).get("family", table_infos[table_id].family),
                events,
                players,
                collections,
            ),
        )
        for candidates in candidate_groups:
            for key, candidate in candidates.items():
                existing = evidence.get(key)
                if existing is None or existing.player_id == candidate.player_id:
                    evidence[key] = candidate
                else:
                    evidence.pop(key)
    evidence = _retain_bijective_native_seat_evidence(evidence)
    propagated = _propagate_native_seat_evidence(evidence, rosters, dealt_seats, hand_order)
    propagated = _retain_bijective_native_seat_evidence(propagated)
    eliminated = _eliminate_unique_native_dealt_seats(propagated, rosters, player_names, dealt_seats)
    return _retain_bijective_native_seat_evidence(eliminated)


def _infer_native_seat_evidence_from_opaque_funds(
    messages: list[NativeProtocolMessage], table_ids: set[int]
) -> dict[tuple[int, int, int], NativeSeatEvidence]:
    """Retain the rejected opaque-funds experiment for capture analysis only.

    ``stack_units`` is currently an opaque native funds representation. Its
    direction contradicted a known winner/action sequence and must not become
    normalized player evidence.
    """
    previous_by_table: dict[int, NativeGameStateSnapshot] = {}
    candidates: dict[tuple[int, int, int], set[tuple[int, str]]] = {}
    rosters: dict[tuple[int, int], set[int]] = {}
    player_names: dict[tuple[int, int], dict[int, str]] = {}
    dealt_seats: dict[tuple[int, int], set[int]] = {}
    hand_order: dict[int, list[int]] = {}
    for message in messages:
        snapshot = extract_game_state(message, table_ids)
        if snapshot is None:
            continue
        hand_key = (snapshot.table_id, snapshot.hand_id)
        rosters.setdefault(hand_key, set()).update(player.player_id for player in snapshot.players)
        player_names.setdefault(hand_key, {}).update((player.player_id, player.name) for player in snapshot.players)
        ordered_hands = hand_order.setdefault(snapshot.table_id, [])
        if snapshot.hand_id not in ordered_hands:
            ordered_hands.append(snapshot.hand_id)
        previous = previous_by_table.get(snapshot.table_id)
        transitions = diff_game_states(previous, snapshot) if previous else ()
        native_events = extract_native_animation_events(message, table_ids)
        dealt_seats.setdefault(hand_key, set()).update(
            event.seat_idx for event in native_events if event.type_code == 1
        )
        action_events = [event for event in native_events if event.type_code == 9]
        decreases = [transition for transition in transitions if transition.delta < 0]
        if len(action_events) == 1 and len(decreases) == 1:
            event = action_events[0]
            transition = decreases[0]
            key = (snapshot.table_id, snapshot.hand_id, event.seat_idx)
            candidates.setdefault(key, set()).add((transition.player_id, transition.player_name))
        previous_by_table[snapshot.table_id] = snapshot

    evidence = {}
    for key, identities in candidates.items():
        if len(identities) != 1:
            continue
        player_id, player_name = next(iter(identities))
        evidence[key] = NativeSeatEvidence(key[0], key[1], key[2], player_id, player_name, "unique_raw_funds_decrease")
    evidence = _retain_bijective_native_seat_evidence(evidence)
    propagated = _propagate_native_seat_evidence(evidence, rosters, dealt_seats, hand_order)
    propagated = _retain_bijective_native_seat_evidence(propagated)
    eliminated = _eliminate_unique_native_dealt_seats(propagated, rosters, player_names, dealt_seats)
    return _retain_bijective_native_seat_evidence(eliminated)


def _retain_bijective_native_seat_evidence(
    evidence: dict[tuple[int, int, int], NativeSeatEvidence],
) -> dict[tuple[int, int, int], NativeSeatEvidence]:
    """Reject a hand's anchors when one player is assigned to multiple native seats."""
    seats_by_player: dict[tuple[int, int, int], set[int]] = {}
    for (table_id, hand_id, seat_idx), item in evidence.items():
        seats_by_player.setdefault((table_id, hand_id, item.player_id), set()).add(seat_idx)
    conflicted_players = {key for key, seats in seats_by_player.items() if len(seats) > 1}
    return {
        key: item
        for key, item in evidence.items()
        if (item.table_id, item.hand_id, item.player_id) not in conflicted_players
    }


def _eliminate_unique_native_dealt_seats(
    evidence: dict[tuple[int, int, int], NativeSeatEvidence],
    rosters: dict[tuple[int, int], set[int]],
    player_names: dict[tuple[int, int], dict[int, str]],
    dealt_seats: dict[tuple[int, int], set[int]],
) -> dict[tuple[int, int, int], NativeSeatEvidence]:
    result = dict(evidence)
    for (table_id, hand_id), player_ids in rosters.items():
        seats = dealt_seats.get((table_id, hand_id), set())
        known = {
            seat_idx: item.player_id
            for (event_table, event_hand, seat_idx), item in result.items()
            if (event_table, event_hand) == (table_id, hand_id)
        }
        remaining_seats = seats - known.keys()
        remaining_players = player_ids - set(known.values())
        if len(seats) != len(player_ids) or len(remaining_seats) != 1 or len(remaining_players) != 1:
            continue
        seat_idx = next(iter(remaining_seats))
        player_id = next(iter(remaining_players))
        result[(table_id, hand_id, seat_idx)] = NativeSeatEvidence(
            table_id,
            hand_id,
            seat_idx,
            player_id,
            player_names[(table_id, hand_id)][player_id],
            "unique_dealt_seat_elimination",
        )
    return result


def _propagate_native_seat_evidence(
    evidence: dict[tuple[int, int, int], NativeSeatEvidence],
    rosters: dict[tuple[int, int], set[int]],
    dealt_seats: dict[tuple[int, int], set[int]],
    hand_order: dict[int, list[int]],
) -> dict[tuple[int, int, int], NativeSeatEvidence]:
    propagated = dict(evidence)
    for table_id, hands in hand_order.items():
        segments: list[list[int]] = []
        for hand_id in hands:
            previous_hand = segments[-1][-1] if segments else None
            signature_changed = previous_hand is not None and (
                rosters[(table_id, previous_hand)] != rosters[(table_id, hand_id)]
                or dealt_seats.get((table_id, previous_hand), set()) != dealt_seats.get((table_id, hand_id), set())
            )
            if not segments or signature_changed:
                segments.append([])
            segments[-1].append(hand_id)
        for segment in segments:
            _propagate_native_roster_segment(propagated, evidence, rosters, table_id, segment)
    return propagated


def _propagate_native_roster_segment(
    propagated: dict[tuple[int, int, int], NativeSeatEvidence],
    evidence: dict[tuple[int, int, int], NativeSeatEvidence],
    rosters: dict[tuple[int, int], set[int]],
    table_id: int,
    segment: list[int],
) -> None:
    identities_by_seat: dict[int, set[tuple[int, str]]] = {}
    for hand_id in segment:
        for (event_table, event_hand, seat_idx), item in evidence.items():
            if (event_table, event_hand) == (table_id, hand_id):
                identities_by_seat.setdefault(seat_idx, set()).add((item.player_id, item.player_name))
    for hand_id in segment:
        for seat_idx, identities in identities_by_seat.items():
            if len(identities) != 1:
                continue
            player_id, player_name = next(iter(identities))
            if player_id not in rosters[(table_id, hand_id)]:
                continue
            key = (table_id, hand_id, seat_idx)
            propagated.setdefault(
                key,
                NativeSeatEvidence(
                    table_id,
                    hand_id,
                    seat_idx,
                    player_id,
                    player_name,
                    "stable_consecutive_roster",
                ),
            )


def summarize_native_hands(messages: list[NativeProtocolMessage]) -> list[NativeHandSummary]:
    """Identify stable table/hand ids without pretending native fields are decoded."""
    table_infos: dict[int, NativeTableInfo] = {}
    table_names: dict[int, str | None] = {}
    for message in messages:
        payload = message.payload
        message_type = int.from_bytes(payload[:2], "little") if len(payload) >= 2 else -1
        table_info = extract_table_info(message)
        if table_info:
            table_infos[table_info.table_id] = table_info
            table_names[table_info.table_id] = table_info.name
        elif message_type == 0 and len(payload) >= 10:
            table_names.setdefault(int.from_bytes(payload[6:10], "little"), None)

    ofc_table_ids = _observed_ofc_table_ids(messages)

    snapshots: dict[tuple[int, int], list[int]] = {}
    hand_players: dict[tuple[int, int], dict[int, str]] = {}
    for message in messages:
        snapshot = extract_game_state(message, set(table_names))
        if snapshot:
            key = (snapshot.table_id, snapshot.hand_id)
            snapshots.setdefault(key, []).append(snapshot.round_number)
            players = hand_players.setdefault(key, {})
            players.update((player.player_id, player.name) for player in snapshot.players)

    return [
        NativeHandSummary(
            table_id,
            hand_id,
            table_names.get(table_id),
            count,
            "ofc"
            if table_id in ofc_table_ids
            else table_infos.get(table_id, NativeTableInfo(0, "", None, "unknown")).family,
            table_infos[table_id].tournament_id if table_id in table_infos else None,
            tuple(dict.fromkeys(round_number for round_number in rounds if round_number >= 0)),
            tuple(hand_players.get((table_id, hand_id), {}).values()),
        )
        for (table_id, hand_id), rounds in snapshots.items()
        for count in (len(rounds),)
    ]


def _native_capture_moment(value: object) -> datetime | None:
    """One ISO capture timestamp as a datetime, or None if it cannot be read."""
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _hand_predates_roster(hand: dict, anchor: datetime | None) -> bool:
    """Whether this hand was already under way when the roster was sent.

    The roster used as the ledger's anchor is the *fullest* one, not the first:
    a player sitting down makes the room send a longer one later in the capture,
    and that one wins. Its balances describe the table at its own moment, so a
    hand that had already been played by then cannot be anchored on it -- doing
    so wrote a later balance as that hand's startCash and then rolled every hand
    after it forward from the wrong number.

    Answers False whenever the two moments cannot be compared (a timestamp
    missing, unparsable, or one aware and the other naive), which leaves the
    ledger exactly where it was rather than silently dropping hands.
    """
    if anchor is None:
        return False
    moment = _native_capture_moment(hand.get("timestamp"))
    if moment is None or (moment.tzinfo is None) != (anchor.tzinfo is None):
        return False
    return moment < anchor


def add_native_starting_stacks(  # noqa: C901
    hands: list[dict], messages: list[NativeProtocolMessage]
) -> None:
    """Anchor table stacks on the first roster and roll them through exact settlements."""
    login_names = {name for message in messages if (name := extract_native_outbound_login_name(message)) is not None}
    local_player = next(iter(login_names)) if len(login_names) == 1 else None
    # Not named `requests`: shadowing the HTTP library's name makes every static
    # analyser read `requests.get(table_id)` below as an un-timed web request.
    seat_requests: dict[int, dict] = {}
    rosters: dict[int, dict] = {}
    for message in messages:
        request = parse_native_outbound_seat_request(message)
        if request is not None:
            seat_requests[request["table_id"]] = request
        roster = extract_native_table_player_stacks(message)
        if roster is not None:
            usable_players = [player for player in roster["players"] if player["name"] != "RESERVED"]
            existing = rosters.get(roster["table_id"])
            existing_count = len(existing["players"]) if existing is not None else 0
            if len(usable_players) > existing_count:
                rosters[roster["table_id"]] = {**roster, "players": usable_players}

    for table_id, roster in rosters.items():
        running_stacks = {player["name"]: player["starting_stack"] for player in roster["players"]}
        started = False
        anchor = _native_capture_moment(roster.get("timestamp"))
        for hand in (item for item in hands if item["table_id"] == table_id):
            if _hand_predates_roster(hand, anchor):
                # Left unlabelled rather than labelled wrongly. `started` is
                # untouched, so a hand skipped here is not the gap that stops a
                # ledger already rolling -- the ledger has not begun.
                continue
            actions = hand.get("actions") or []
            if any(
                player.get("starting_stack_source") == _NATIVE_SEAT_FUNDS_STACK_SOURCE for player in hand["players"]
            ):
                # Already exact, read off the seat funds and closed against the
                # hand's own settlement; the roster ledger only rolls through.
                _roll_native_stacks_forward(running_stacks if started else {}, hand, actions)
                continue
            if not actions:
                # Nothing here can say how much money moved in this hand, so the
                # ledger no longer knows what anyone holds. Before the anchor is
                # placed that costs nothing -- the roster still describes the
                # table, and the capture routinely opens on a hand or two it
                # joined mid-way. Once the ledger is rolling it is fatal: the
                # next hand would be handed the stacks from before the gap and
                # they would be stored as its exact starting stacks. Verified
                # against the room's own history: hand 301461706 on table 24812
                # is unaccounted, and the hand after it was given 4.10 where the
                # history says 4.34.
                if started:
                    break
                continue
            if any(player["name"] not in running_stacks for player in hand["players"]):
                # A player the ledger has never seen sat down: their starting
                # stack is unknown, so this hand cannot be labelled. It is still
                # fully accounted for the players it does know -- their
                # contributions and collections are all in this hand -- so the
                # ledger rolls on rather than going stale behind them.
                if started:
                    _roll_native_stacks_forward(running_stacks, hand, actions)
                continue
            _label_native_starting_stacks(
                hand,
                running_stacks,
                anchored=not started,
                anchor_source=roster["source"],
                request=seat_requests.get(table_id),
                local_player=local_player,
            )
            started = True
            _roll_native_stacks_forward(running_stacks, hand, actions)


def _label_native_starting_stacks(
    hand: dict,
    running_stacks: dict[str, int],
    *,
    anchored: bool,
    anchor_source: str,
    request: dict | None,
    local_player: str | None,
) -> None:
    """Write one hand's starting stacks, and say where each of them came from.

    ``anchored`` marks the hand the ledger starts on: its stacks are the roster's
    own reading, and only there can the local player's seat request corroborate
    them. Every hand after it is the arithmetic of the hands before.
    """
    for player in hand["players"]:
        name = player["name"]
        player["starting_stack"] = running_stacks[name]
        source = anchor_source if anchored else "exact_prior_hand_ledger"
        if (
            anchored
            and request is not None
            and name == local_player
            and player.get("seat_idx") == request["seat_idx"]
            and running_stacks[name] == request["requested_stack_native"]
        ):
            source = "corroborated_native_type_11_and_type_23"
        player["starting_stack_source"] = source


def _roll_native_stacks_forward(running_stacks: dict[str, int], hand: dict, actions: list[dict]) -> None:
    """Apply one fully accounted hand's settlement to every tracked stack."""
    for name in running_stacks:
        contributions = sum(
            action.get("amount", 0)
            for action in actions
            if action.get("player") == name and action.get("type") not in {"folds", "checks", "uncalled"}
        )
        returned = sum(
            action.get("amount", 0)
            for action in actions
            if action.get("player") == name and action.get("type") == "uncalled"
        )
        collected = sum(item["amount_native"] for item in hand.get("collections", []) if item.get("player") == name)
        running_stacks[name] += collected + returned - contributions


def promote_native_omaha_importability(hands: list[dict]) -> None:
    """Enable only heads-up Omaha hands proven complete by native evidence."""
    for hand in hands:
        if hand["game"]["category"] != "omahahi" or len(hand["players"]) != 2:
            continue
        # Hand.getGameTypeAsString indexes its limit map directly; an inferred
        # category with no confirmed betting structure must remain capture-only.
        if hand["gametype"].get("limitType") not in {"nl", "pl", "fl", "cn", "cp"}:
            continue
        audit = hand["metadata"]["importability"]
        small_blind = next((action for action in hand["actions"] if action["type"] == "small blind"), None)
        button_player = small_blind and next(
            (player for player in hand["players"] if player["name"] == small_blind["player"]), None
        )
        complete = (
            bool(hand["actions"])
            and hand["native_hero_hole_cards"] is not None
            and all(player.get("seat_idx") is not None for player in hand["players"])
            and all(player.get("starting_stack") is not None for player in hand["players"])
            and audit["dealer_hand_started"]
            and audit["dealer_hand_complete"]
            and audit["settlement_conservation_complete"]
            and audit["has_small_blind"]
            and audit["has_big_blind"]
            and audit["has_collection"]
            and button_player is not None
        )
        if not complete:
            continue
        assert button_player is not None
        hand["buttonpos"] = button_player["seat_idx"]
        hand["metadata"]["button_source"] = "heads_up_small_blind_is_button"
        hand["game"]["fpdb_supported"] = True
        audit.update(importable=True, status="importable", reasons=[])


def promote_native_board_importability(hands: list[dict]) -> None:  # noqa: C901 - conservative evidence gates
    """Allow complete mixed-game board hands when seats and settlement agree."""
    for hand in hands:
        game, audit = hand["game"], hand["metadata"]["importability"]
        if game["category"] not in {"holdem", "omahahi", "omahahilo"} or game["base"] != "hold":
            continue
        ledger = hand.get("native_seat_ledger") or {}
        actions = hand.get("actions") or []
        participants = _native_hand_participants(hand)
        seats = {p["name"]: p["seat_idx"] for p in hand["players"] if isinstance(p.get("seat_idx"), int)}
        small = next((a["player"] for a in actions if a["type"] == "small blind"), None)
        big = next((a["player"] for a in actions if a["type"] == "big blind"), None)
        capacity = hand["gametype"]["maxSeats"]
        required_board = max(({"FLOP": 3, "TURN": 4, "RIVER": 5}.get(a["street"], 0) for a in actions), default=0)
        known_events = all(
            event["action_code"] in _NATIVE_ACTION_LABELS
            or (event["action_code"] in {10, 11, 16} and event["funds"] == 0)
            for step in hand["steps"]
            for event in step["native_events"]
            if event["type_code"] == 9
        )
        if not (
            actions
            and participants
            and known_events
            and participants <= seats.keys()
            and ledger.get("closed")
            and audit["complete_action_players"]
            and audit["settlement_conservation_complete"]
            and audit["dealer_hand_started"]
            and audit["dealer_hand_complete"]
            and audit["has_collection"]
            and small in participants
            and big in participants
            and small != big
            and hand["gametype"]["limitType"] in {"nl", "pl", "fl"}
            and hand["gametype"]["sb"] > 0
            and hand["gametype"]["bb"] > 0
            and (hand["gametype"]["type"] != "tour" or hand.get("tournament_id") is not None)
            and len(hand.get("board") or []) >= required_board
            and hand["metadata"].get("board_private_cards_complete", True)
            and isinstance(capacity, int)
            and capacity >= 2
        ):
            continue
        if len(participants) == 2:
            button = seats[small]
        else:
            button = min((seats[n] for n in participants if n != small),
                         key=lambda seat: (seats[small] - seat) % capacity)
        next_after_small = min(
            (n for n in participants if n != small), key=lambda n: (seats[n] - seats[small]) % capacity
        )
        if next_after_small != big:
            continue
        hand["buttonpos"] = button
        hand["metadata"]["button_source"] = "verified_blind_seat_order"
        hand["metadata"]["board_verified"] = True
        game["fpdb_supported"] = True
        audit.update(importable=True, status="importable", reasons=[])


def promote_native_stud_importability(hands: list[dict]) -> None:
    """Enable stud hands whose every action, seat, amount and stack is proven.

    Seats come from the snapshot's seat array, which names the player behind
    each action index; amounts are the actions' own and must add up exactly to
    what the Dealer paid out and returned; every participant's starting stack
    must close against the funds the room shows at the end. A hand missing any
    of it -- a seat the snapshots disagree on, an action the capture missed, a
    hand joined after the deal -- stays capture-only (#829).
    """
    for hand in hands:
        if hand["game"]["base"] != "stud" or hand["gametype"].get("limitType") != "fl":
            continue
        audit = hand["metadata"]["importability"]
        ledger = hand.get("native_seat_ledger") or {}
        participants = _native_hand_participants(hand)
        seats = [player.get("seat_idx") for player in hand["players"] if player["name"] in participants]
        complete = (
            bool(hand["actions"])
            and bool(participants)
            and all(isinstance(seat, int) for seat in seats)
            and len(set(seats)) == len(seats)
            and all(
                player.get("starting_stack") is not None for player in hand["players"] if player["name"] in participants
            )
            and ledger.get("closed") is True
            and audit["complete_action_players"]
            and audit["dealer_hand_started"]
            and audit["dealer_hand_complete"]
            and audit["has_collection"]
            and hand["metadata"]["action_reconstruction"]["status"] == "complete"
            and hand["gametype"].get("ante", 0) > 0
            and hand["gametype"].get("bb", 0) > 0
            and (hand["gametype"]["type"] != "tour" or hand.get("tournament_id") is not None)
        )
        if not complete:
            continue
        hand["game"]["fpdb_supported"] = True
        audit.update(importable=True, status="importable", reasons=[])


def promote_native_draw_importability(hands: list[dict]) -> None:  # noqa: C901 - conservative import gates
    """Enable only reconciled draw hands with proven seats and draw counts."""
    for hand in hands:
        game, audit = hand["game"], hand["metadata"]["importability"]
        if game["base"] != "draw" or game["category"] not in _NATIVE_DRAW_CATEGORIES:
            continue
        ledger = hand.get("native_seat_ledger") or {}
        actions = hand.get("actions") or []
        if not (
            actions
            and ledger.get("closed")
            and audit["complete_action_players"]
            and audit["settlement_conservation_complete"]
            and audit["has_small_blind"]
            and audit["has_big_blind"]
            and audit["has_collection"]
            and audit["dealer_hand_started"]
            and audit["dealer_hand_complete"]
            and hand["metadata"].get("draw_private_cards_complete")
            and hand["gametype"]["limitType"] in {"nl", "pl", "fl"}
            and hand["gametype"]["sb"] > 0
            and hand["gametype"]["bb"] > 0
            and (hand["gametype"]["type"] != "tour" or hand.get("tournament_id") is not None)
        ):
            if not ledger.get("closed"):
                audit["reasons"].append("per-seat draw ledger does not close")
            if not actions:
                audit["reasons"].append("draw decisions or betting actions are incomplete")
            if not audit["dealer_hand_started"] or not audit["dealer_hand_complete"]:
                audit["reasons"].append("dealer did not confirm both hand boundaries")
            continue
        seats = {p["name"]: p["seat_idx"] for p in hand["players"] if isinstance(p.get("seat_idx"), int)}
        participants = _native_hand_participants(hand)
        small = next((a["player"] for a in actions if a["type"] == "small blind"), None)
        big = next((a["player"] for a in actions if a["type"] == "big blind"), None)
        if not participants <= seats.keys() or small not in seats or big not in seats:
            audit["reasons"].append("draw participant or blind seat is not proven")
            continue
        capacity = hand["gametype"]["maxSeats"]
        if not isinstance(capacity, int) or capacity < 2:
            continue
        # Accept heads-up or an occupied seat immediately before the small
        # blind. A gap could be a dead button, so it remains capture-only.
        if len(participants) == 2:
            button = seats[small]
        else:
            button = (seats[small] - 1) % capacity
            if button not in {seats[n] for n in participants}:
                audit["reasons"].append("button seat cannot be proven from blind order")
                continue
        next_after_small = min(
            (n for n in participants if n != small),
            key=lambda n: (seats[n] - seats[small]) % capacity,
            default=None,
        )
        if next_after_small != big:
            audit["reasons"].append("blind seat order is inconsistent")
            continue
        hand["buttonpos"] = button
        hand["metadata"]["button_source"] = "verified_blind_seat_order"
        game["fpdb_supported"] = True
        audit.update(importable=True, status="importable", reasons=[])


def _native_bomb_pot_amount(action_evidence: list[dict]) -> int:
    """The ante money that seeded a bomb pot, in cents, or 0 if this is not one.

    Derived from the hand, never from the table's name. A "Bomb Pot" table deals
    ordinary blind hands between its bomb pots -- on the captured
    "No-Rake Micro Stakes PLO Double Board Bomb Pots #1" only 8 of 72 hands were
    bomb pots -- so the name alone mislabelled the great majority of them, and
    ``_apply_special_hand_fields`` then stored 1 where the hand-history importer
    stores the ante total.

    A bomb pot is antes with no blind posted, the same test the text parser uses
    (SealsWithClubsToFpdb.readSTP). For real money one native unit is one cent,
    so the native total needs no conversion.
    """
    antes = [a for a in action_evidence if a.get("action") == "ante" and "amount_native" in a]
    if not antes:
        return 0
    if any(a.get("action") in {"small_blind", "big_blind"} for a in action_evidence):
        # Antes alongside blinds are an ordinary tournament level, not a bomb pot.
        return 0
    return sum(int(a["amount_native"]) for a in antes)


def _native_board_output(
    final_boards: tuple[tuple[str, ...], ...],
    action_evidence: list[dict] | None = None,
    *,
    courchevel: bool = False,
    community_game: bool = True,
) -> dict:
    """Build board streets, keeping Courchevel's exposed flopet on preflop."""
    final_board = final_boards[0] if final_boards else ()
    community: dict[str, list[str]] = {}
    board_dicts = []
    for board_index, board in enumerate(final_boards, start=1):
        suffix = "" if board_index == 1 else str(board_index)
        board_dict = {}
        if courchevel and board_index == 1 and board:
            community["PREFLOP"] = [board[0]]
        if len(board) >= 3:
            flop = board[1:3] if courchevel else board[:3]
            community[f"FLOP{suffix}"] = list(flop)
            board_dict["FLOP"] = list(flop)
        if len(board) >= 4:
            community[f"TURN{suffix}"] = [board[3]]
            board_dict["TURN"] = [board[3]]
        if len(board) >= 5:
            community[f"RIVER{suffix}"] = [board[4]]
            board_dict["RIVER"] = [board[4]]
        board_dicts.append(board_dict)

    shared_flop = len(final_boards) > 1 and all(
        len(board) >= 3 and board[:3] == final_boards[0][:3] for board in final_boards[1:]
    )
    # A room/table label is not enough to call the hand a double-board bomb
    # pot: this table can also produce a normal hand that runs the turn and
    # river twice. Independent flops identify a true double-board hand;
    # identical flops followed by divergent streets identify run-it-twice.
    is_double_board = len(final_boards) > 1 and not shared_flop
    # Cents, from this hand's own antes (see _native_bomb_pot_amount): 0 for the
    # ordinary blind hands a bomb-pot table deals between its bomb pots.
    # Only a board game has a bomb pot. Stud and draw are antes without blinds
    # on every hand, which this test would otherwise take for one -- and
    # DerivedStats then cancels the hand's third-street VPIP and aggression.
    bomb_pot_amount = _native_bomb_pot_amount(action_evidence or []) if community_game else 0
    return {
        "board": list(final_board),
        "boards": board_dicts,
        "run_it_times": len(final_boards) if len(final_boards) > 1 else 1,
        "double_board": is_double_board,
        "bomb_pot": bomb_pot_amount,
        "community": community,
    }


def normalize_native_hands(messages: list[NativeProtocolMessage], *, raw_ref: str) -> list[dict]:
    """Build capture-only FPDB-aligned envelopes from confirmed native fields.

    Each injected client is normalized on its own. Snapshots are grouped by
    (table id, hand id), which two clients watching the same table both produce:
    merged, their independently timed copies become one timeline, with stacks
    stepping backwards wherever one client lags the other -- enough to synthesize
    wrong actions, or to fail settlement conservation and drop the hand. Keeping
    the sources apart and taking the most complete envelope per hand avoids that
    without changing anything for the single client that is the normal case.
    """
    sources = {message.source_id for message in messages}
    if len(sources) <= 1:
        return _normalize_native_hands_one_source(messages, raw_ref=raw_ref)

    best: dict[tuple[int, int], dict] = {}
    richest_boards: dict[tuple[int, int], dict] = {}
    order: list[tuple[int, int]] = []
    for source in sorted(sources):
        subset = [message for message in messages if message.source_id == source]
        for hand in _normalize_native_hands_one_source(subset, raw_ref=raw_ref):
            key = (hand.get("table_id", 0), hand.get("hand_id", 0))
            previous = best.get(key)
            if previous is None:
                order.append(key)
                best[key] = hand
            elif _native_envelope_rank(hand) > _native_envelope_rank(previous):
                best[key] = hand
            boards = richest_boards.get(key)
            if boards is None or _native_complete_boards(hand) > _native_complete_boards(boards):
                richest_boards[key] = hand
    for key, hand in best.items():
        _adopt_native_board_evidence(hand, richest_boards[key])
    return [best[key] for key in order]


#: What _native_board_output derives from the boards, and nothing else. bomb_pot
#: is not here: it comes from the hand's antes, so it belongs to the copy whose
#: actions were chosen.
_NATIVE_BOARD_FIELDS = ("board", "boards", "run_it_times", "double_board", "community")


def _adopt_native_board_evidence(chosen: dict, richer: dict) -> None:
    """Give the chosen copy the most complete boards any source saw of this hand.

    Importability outranks board completeness, and it has to: a copy that cannot
    be built is not a substitute for one that can. But that made the two
    mutually exclusive, and losing the boards is permanent -- once the chosen
    copy is imported the tailer retires the hand key, so no later copy can repair
    the stored hand, and the second board of a double board is gone for good.

    They are not alternatives at all. Both copies describe one deal at one table,
    so the fuller board set is simply more of the same hand, and it can be given
    to the copy that is actually importable.
    """
    if chosen is richer or _native_complete_boards(richer) <= _native_complete_boards(chosen):
        return
    for field in _NATIVE_BOARD_FIELDS:
        if field in richer:
            chosen[field] = richer[field]


def _native_complete_boards(hand: dict) -> int:
    """How many of this copy's boards are whole, by the repair path's definition.

    ``_native_board_rows`` takes a board only when FLOP+TURN+RIVER give it five
    cards, and refuses the set outright if any board falls short. Counting the
    same thing here is what lets the ranking below prefer the copy that can
    actually be used.
    """
    boards = hand.get("boards")
    if not isinstance(boards, list):
        return 0
    complete = 0
    for board in boards:
        if not isinstance(board, dict):
            continue
        cards = [card for street in ("FLOP", "TURN", "RIVER") for card in board.get(street, [])]
        if len(cards) >= 5:
            complete += 1
    return complete


#: The audit flags the legacy importer requires before it will build a hand.
#: Named here so the ranking below and http_capture_db_import ask the same
#: question: they used to disagree, and the ranking then preferred a copy the
#: importer would refuse.
NATIVE_IMPORT_AUDIT_FLAGS = (
    "complete_action_players",
    "settlement_conservation_complete",
    "has_small_blind",
    "has_big_blind",
    "has_collection",
)


def _native_hand_participants(hand: dict) -> set[str]:
    """The players a build would actually seat: the ones who took part.

    The envelope lists everyone sitting at the table, dealt into this hand or
    not, and the builder drops those who took no part in it. Seat evidence is
    derived from the deal, so someone sitting the hand out legitimately has no
    seat -- which is why the seat check below asks about the participants and
    not about the whole roster.
    """
    names = {action.get("player") for action in hand.get("actions") or ()}
    names.update(item.get("player") for item in hand.get("collections") or ())
    names.discard(None)
    return names


def native_hand_is_publicly_importable(hand: dict) -> bool:
    """Whether the legacy importer would build a Hand.py hand from this copy.

    ``audit["importable"]`` cannot answer this: ``audit_native_hand`` always
    writes it False and only ``promote_native_omaha_importability`` ever raises
    it, so every Hold'em copy reads as not importable however complete it is.
    The importer never looks at that flag -- it reads the individual audit flags
    below -- which is why this has to as well.
    """
    base = (hand.get("game") or {}).get("base")
    audit = (hand.get("metadata") or {}).get("importability") or {}
    if base == "stud" or (base == "draw" and hand["game"].get("category") in _NATIVE_DRAW_CATEGORIES):
        # Stud has no blinds for the flags below to find; its own promoter
        # checks seats, amounts and the closed ledger, and only it raises the flag.
        return audit.get("importable") is True and bool(hand.get("actions"))
    if base != "hold":
        return False
    # Normalized board hands must pass the per-seat and boundary checks too.
    if "board_private_cards_complete" in (hand.get("metadata") or {}) and not hand["metadata"].get("board_verified"):
        return False
    if not (
        all(audit.get(flag) is True for flag in NATIVE_IMPORT_AUDIT_FLAGS)
        and bool(hand.get("actions"))
        and bool(hand.get("players"))
    ):
        return False
    # Action and settlement evidence can be complete while seat evidence is
    # not, and Hand.addPlayer refuses two players in one seat -- which is what
    # two unresolved seats are. Asked here as well as in the builder so the
    # ranking between two clients' copies of a hand prefers the one that can
    # actually be seated, rather than choosing a seatless copy and losing a
    # hand the other client had whole.
    participants = _native_hand_participants(hand)
    seats = [player.get("seat_idx") for player in hand.get("players") or () if player.get("name") in participants]
    return all(isinstance(seat, int) for seat in seats) and len(set(seats)) == len(seats)


def _native_envelope_rank(hand: dict) -> tuple:
    """How usable one copy of a hand is, for choosing between two clients' views.

    Snapshot count alone is the wrong measure: collections, actions and player
    evidence arrive in their own messages and do not add steps, so one client can
    hold an importable envelope while another holds the same number of snapshots
    and nothing else -- and picking the latter skips a hand that was ready.

    Complete boards come second, ahead of every other kind of evidence, because
    they are what this whole path exists to recover: the text history writes one
    board of a double board and pays out for two, and _native_board_rows repairs
    that only from a copy whose boards are all five cards. Ranked below
    importability but above the rest, because a hand can be worth its boards
    while still not being importable on its own -- that is exactly the case the
    repair handles.
    """
    return (
        native_hand_is_publicly_importable(hand),
        _native_complete_boards(hand),
        bool((hand.get("game") or {}).get("fpdb_supported")),
        len(hand.get("actions") or ()),
        len(hand.get("collections") or ()),
        len(hand.get("action_evidence") or ()),
        len(hand.get("steps") or ()),
    )


def _normalize_native_hands_one_source(  # noqa: C901, PLR0912, PLR0915 - linear protocol normalization
    messages: list[NativeProtocolMessage], *, raw_ref: str
) -> list[dict]:
    """Normalize the messages of a single capture source."""
    table_infos = {info.table_id: info for message in messages if (info := extract_table_info(message)) is not None}
    outbound_actions_by_hand = _collect_native_outbound_actions(messages)
    login_names = {name for message in messages if (name := extract_native_outbound_login_name(message)) is not None}
    local_player = next(iter(login_names)) if len(login_names) == 1 else None
    ofc_table_ids = _observed_ofc_table_ids(messages)
    ofc_variants = _observed_ofc_variants(messages, set(table_infos), ofc_table_ids)
    grouped: dict[tuple[int, int], list[NativeGameStateSnapshot]] = {}
    collections_by_hand: dict[tuple[int, int], list[NativeCollectionEvent]] = {}
    dealer_collections_by_hand = _collect_native_dealer_wins(messages, table_infos)
    dealer_returns_by_hand = _collect_native_dealer_returns(messages, table_infos)
    dealer_events_by_hand = _collect_native_dealer_events(messages, table_infos)
    game_changes_by_hand = _collect_native_game_changes(messages, table_infos)
    ofc_game_starts_by_hand = _collect_native_ofc_game_starts(messages, table_infos)
    evaluated_cards_by_hand: dict[tuple[int, int], set[tuple[str, ...]]] = {}
    for message in messages:
        snapshot = extract_game_state(message, set(table_infos))
        if snapshot:
            key = (snapshot.table_id, snapshot.hand_id)
            grouped.setdefault(key, []).append(snapshot)
            collections_by_hand.setdefault(key, []).extend(extract_native_collections(message, set(table_infos)))
            evaluated_cards_by_hand.setdefault(key, set()).update(_extract_evaluated_cards(message, set(table_infos)))

    seat_evidence = _build_normalized_native_seat_evidence(
        grouped,
        table_infos,
        game_changes_by_hand,
        collections_by_hand,
        dealer_collections_by_hand,
        dealer_returns_by_hand,
        outbound_actions_by_hand,
    )

    hands = []
    previous_balances: dict[int, dict[str, int]] = {}
    for (table_id, hand_id), snapshots in grouped.items():
        table = table_infos[table_id]
        native_game = game_changes_by_hand.get((table_id, hand_id))
        family, base, category, limit_type = _resolve_native_hand_game(native_game, table, table_id, ofc_table_ids)
        player_order: dict[int, NativePlayerIdentity] = {}
        for snapshot in snapshots:
            for player in snapshot.players:
                existing = player_order.get(player.player_id)
                if existing is None or existing.stack_units is None:
                    player_order[player.player_id] = player

        hand_seats = _native_hand_seat_map(snapshots)
        # Stud reads each action's player straight off the seat array: the
        # type-9 index is the seat, and the snapshot names who sits there.
        # Board and supported draw games also use the physical seat array.
        supported_draw = family == "draw" and category in _NATIVE_DRAW_CATEGORIES
        board_game = family in {"holdem", "omaha"}
        action_seats = hand_seats if family in {"stud", "drawmaha"} or supported_draw or board_game else {}
        steps = []
        previous_step = None
        for step_num, snapshot in enumerate(snapshots, 1):
            stacks = {player.name: player.stack_units for player in snapshot.players if player.stack_units is not None}
            boards = extract_native_boards(snapshot, family)
            board = boards[0] if boards else ()
            native_events = extract_native_animation_events(
                NativeProtocolMessage(
                    snapshot.captured_at,
                    snapshot.raw_payload,
                    peer_port=snapshot.peer_port,
                ),
                {table_id},
            )
            step = {
                "step_num": step_num,
                "street": _native_round_street_map(family, category).get(snapshot.round_number, "UNKNOWN"),
                "native_round": snapshot.round_number,
                "stacks": stacks,
                "bets": {},
                "board": list(board),
                "boards": [list(b) for b in boards],
                "placed": {},
                "folded": [],
                "pot": 0,
                "raw": {
                    "archive": raw_ref,
                    "peer_port": snapshot.peer_port,
                    "payload_sha256": hashlib.sha256(snapshot.raw_payload).hexdigest(),
                },
                "native_events": [
                    {
                        "event_index": event.event_index,
                        "type_code": event.type_code,
                        "action_code": event.action_code,
                        **(
                            {"action_name_evidence": _NATIVE_ACTION_LABELS[event.action_code]}
                            if event.type_code == 9 and event.action_code in _NATIVE_ACTION_LABELS
                            else {}
                        ),
                        **(
                            {
                                "action_street_evidence": native_action_street(
                                    family,
                                    snapshot.round_number,
                                    tuple(native_event.type_code for native_event in native_events),
                                    category,
                                    event_index=event.event_index,
                                    transition_indexes=tuple(
                                        native_event.event_index
                                        for native_event in native_events
                                        if native_event.type_code in {1, 3}
                                    ),
                                )
                            }
                            if event.type_code == 9
                            else {}
                        ),
                        **(
                            {"animation_name_evidence": "private_card_deal"}
                            if event.type_code == 1 and family in {"holdem", "omaha"} and snapshot.round_number == 1
                            else {}
                        ),
                        **(
                            {"animation_name_evidence": "ofc_card_deal"}
                            if event.type_code == 1 and family == "ofc"
                            else {}
                        ),
                        **(
                            {"ofc_event_evidence": "turn_commit"}
                            if event.type_code == 9 and event.action_code == 21 and family == "ofc"
                            else {}
                        ),
                        **(
                            {"animation_name_evidence": "community_card_reveal"}
                            if event.type_code == 2
                            and family in {"holdem", "omaha"}
                            and snapshot.round_number in {2, 3, 4}
                            else {}
                        ),
                        **(
                            {"animation_name_evidence": "community_deal_transition"}
                            if event.type_code == 3
                            and family in {"holdem", "omaha"}
                            and snapshot.round_number in {2, 3, 4}
                            else {}
                        ),
                        "funds": event.funds,
                        "funds_byte": event.funds,
                        "seat_idx": None,
                        "native_index": event.seat_idx,
                        "raw_hex": event.raw_payload.hex(),
                        **(
                            {
                                "player_id_evidence": resolved.player_id,
                                "player_name_evidence": resolved.player_name,
                                "player_evidence_source": resolved.source,
                            }
                            if (resolved := seat_evidence.get((event.table_id, event.hand_id, event.seat_idx)))
                            else {}
                        ),
                        **(
                            {
                                "seat_idx": event.seat_idx,
                                "player_id_evidence": seated.player_id,
                                "player_name_evidence": seated.name,
                                "player_evidence_source": "native_seat_record",
                            }
                            if event.type_code == 9 and (seated := action_seats.get(event.seat_idx)) is not None
                            else {}
                        ),
                        **({"table_message": event.table_message} if event.table_message is not None else {}),
                        **({"card_mnemonic": event.card_mnemonic} if event.card_mnemonic is not None else {}),
                        **(
                            {"evaluated_cards": list(cards)}
                            if event.card_mnemonic and (cards := parse_native_card_mnemonic(event.card_mnemonic))
                            else {}
                        ),
                    }
                    for event in native_events
                ],
            }
            step["diff"] = diff_snapshot_steps(previous_step, step)
            steps.append(step)
            previous_step = step

        collections = _merge_native_collections(
            collections_by_hand.get((table_id, hand_id), []),
            dealer_collections_by_hand.get((table_id, hand_id), []),
        )
        evaluated_hands = evaluated_cards_by_hand.get((table_id, hand_id), set())
        final_boards = merge_native_boards(
            [extract_native_boards(snapshot, family) for snapshot in snapshots],
        )
        final_board = final_boards[0] if final_boards else ()
        showdown = _build_native_showdown(collections, evaluated_hands, final_board)
        dealer_events = dealer_events_by_hand.get((table_id, hand_id), [])
        ofc_scores = [parsed for event in dealer_events if (parsed := parse_native_ofc_scores(event["text"]))]
        # Draw-game discards are announced exactly by the dealer, so decode them
        # for every family (non-draw hands simply have none).
        native_draws = [parsed for event in dealer_events if (parsed := parse_native_dealer_draw(event["text"]))]
        native_stud_cards = extract_native_stud_upcards(snapshots) if family == "stud" else []
        ofc_payouts = (
            [parsed for event in dealer_events if (parsed := parse_native_ofc_payout(event["text"]))]
            if family == "ofc"
            else []
        )
        ofc_fantasy_land = (
            [parsed for event in dealer_events if (parsed := parse_native_ofc_fantasy_land(event["text"]))]
            if family == "ofc"
            else []
        )
        ofc_game_complete = (
            next(
                (parsed for event in dealer_events if (parsed := parse_native_ofc_game_complete(event["text"]))),
                None,
            )
            if family == "ofc"
            else None
        )
        native_stud_forced_bets, native_stud_betting_structure, action_evidence = _build_native_stud_action_context(
            steps, family
        )
        returned = dealer_returns_by_hand.get((table_id, hand_id), [])
        if supported_draw:
            antes = _native_draw_ante(
                action_evidence, hand_seats, snapshots, previous_balances.get(table_id, {}), collections, returned
            )
            action_evidence = antes + action_evidence
        draw_order = _native_draw_actions(category, steps, native_draws, action_evidence) if supported_draw else None
        native_funds_byte_conserved = (
            (not supported_draw or draw_order is not None)
            and (
                family
                in {
                    "holdem",
                    "omaha",
                    "stud",
                }
                or supported_draw
            )
            and add_native_funds_byte_amounts_if_conserved(action_evidence, collections, returned)
        )
        native_blinds = _native_hand_stakes(
            family,
            native_stud_betting_structure,
            limit_type,
            action_evidence,
            tournament=table.tournament_id is not None,
        )
        if supported_draw:
            native_blinds["ante"] = next((a["funds_byte"] for a in action_evidence if a["action"] == "ante"), 0)
        native_stud_accounting = (
            audit_native_stud_accounting(action_evidence, native_stud_forced_bets, collections, returned)
            if family == "stud"
            else None
        )
        draw_hero, draw_cards = (
            _native_draw_visible_cards(snapshots, steps, category, local_player) if supported_draw else (None, [])
        )
        native_hero_hole_cards = (
            extract_native_hero_hole_cards(snapshots, local_player, 4 if family == "omaha" else 2)
            if board_game
            else None
        )
        if native_hero_hole_cards and board_game:
            native_hero_hole_cards["dealt"] = True
        canonical_actions = (
            build_native_canonical_actions(action_evidence, returned, stud=family == "stud")
            if native_funds_byte_conserved
            else []
        )
        if supported_draw and native_funds_byte_conserved and draw_order is not None:
            canonical_actions = _merge_native_draw_actions(draw_order, action_evidence, returned)
        # Every amount is exact once settlement conserves, so each player's
        # stack can be read off the seat funds and checked against the hand.
        native_seat_ledger = (
            audit_native_seat_ledger(snapshots, hand_seats, action_evidence, collections, returned)
            if native_funds_byte_conserved
            else None
        )
        importability = audit_native_hand(
            steps,
            collections,
            action_evidence=action_evidence,
            stud_accounting=native_stud_accounting,
            settlement_conservation_complete=native_funds_byte_conserved,
            initial_stacks_complete=bool(supported_draw and native_seat_ledger and native_seat_ledger["closed"]),
            private_cards_complete=(
                (
                    local_player is None
                    or local_player not in {a["player"] for a in action_evidence}
                    or any(c["player"] == local_player and c["street"] == "DEAL" for c in draw_cards)
                )
                if supported_draw
                else native_hero_hole_cards is not None
            ),
            dealer_hand_started=any(event["text"] == "New hand started" for event in dealer_events),
            dealer_hand_complete=any(event["text"] == "Hand complete" for event in dealer_events),
        )
        board_output = _native_board_output(
            final_boards,
            action_evidence,
            courchevel=category in {"cour_hi", "cour_hilo"},
            community_game=base == "hold",
        )
        seat_by_player = {seated.player_id: seat_idx for seat_idx, seated in action_seats.items()}
        native_players = [
            {
                "player_id": player.player_id,
                "name": player.name,
                "seat_idx": seat_by_player.get(player.player_id)
                if family == "stud" or supported_draw or board_game
                else next(
                    (
                        seat_idx
                        for (evidence_table, evidence_hand, seat_idx), item in seat_evidence.items()
                        if evidence_table == table_id
                        and evidence_hand == hand_id
                        and item.player_id == player.player_id
                    ),
                    None,
                ),
                "roster_index": roster_index,
                "starting_stack": None,
                "native_opaque_funds_value": player.stack_units,
                "native_status_values": sorted(
                    {
                        observed.native_status
                        for snapshot in snapshots
                        for observed in snapshot.players
                        if observed.player_id == player.player_id and observed.native_status is not None
                    }
                ),
            }
            for roster_index, player in enumerate(player_order.values())
        ]
        _apply_native_seat_ledger(native_players, native_seat_ledger)
        # The room's own capacity when the table descriptor carried it, and
        # otherwise enough seats to hold everyone who was actually dealt in.
        # seat_idx is the physical seat, not a position in a list of occupants:
        # two players at a table can sit in seats 5 and 7, and counting them as
        # a 2-max table left the HUD building two seat windows for players it
        # then placed in the fifth and seventh.
        native_max_seats = _native_table_max_seats_for_hand(table, native_players)
        hands.append(
            {
                "site": "SealsWithClubs",
                **(
                    {"hero": hero}
                    if family == "stud" and (hero := native_stud_local_player(snapshots, local_player))
                    else {}
                ),
                "hand_id": hand_id,
                "table_id": table_id,
                "table_name": table.name,
                "tournament_id": table.tournament_id,
                "timestamp": snapshots[0].captured_at.isoformat(),
                "game": {
                    "label": native_game["game_label"] if native_game else table.name,
                    "base": base,
                    "category": category,
                    "limit_type": limit_type,
                    "fpdb_supported": False,
                    **({"ofc_variant": ofc_variants.get(table_id, "unresolved")} if family == "ofc" else {}),
                },
                "gametype": {
                    "type": "tour" if table.tournament_id else "ring",
                    "base": base,
                    "category": category,
                    "limitType": limit_type,
                    "currency": "room_native",
                    "sb": native_blinds["sb"],
                    "bb": native_blinds["bb"],
                    "ante": native_blinds["ante"],
                    "mix": "none",
                    "maxSeats": native_max_seats,
                },
                "streets": {"allStreets": _native_street_profile(family, category)},
                "players": native_players,
                "steps": steps,
                **board_output,
                **({"hero": draw_hero} if supported_draw and draw_hero else {}),
                **({"hero": local_player} if board_game and native_hero_hole_cards else {}),
                "holecards": draw_cards
                if supported_draw
                else _native_envelope_holecards(
                    family, native_stud_cards, native_hero_hole_cards, canonical_actions, collections
                ),
                "action_evidence": action_evidence,
                "outbound_action_evidence": outbound_actions_by_hand.get((table_id, hand_id), []),
                "actions": canonical_actions,
                "collections": collections,
                "returned": returned,
                "dealer_events": dealer_events,
                "ofc_result": next((result for result in ofc_scores if result["kind"] == "hand"), None),
                "ofc_total": next((result for result in ofc_scores if result["kind"] == "total"), None),
                "ofc_payouts": ofc_payouts,
                "ofc_fantasy_land": ofc_fantasy_land,
                "ofc_game_complete": ofc_game_complete,
                "ofc_game_start": ofc_game_starts_by_hand.get((table_id, hand_id)) if family == "ofc" else None,
                "ofc_showdown_rows": extract_native_ofc_showdown_rows(snapshots) if family == "ofc" else [],
                "native_draws": native_draws,
                # Hybrid board layout is not yet verified on a complete hand.
                # Retain footer candidates for inspection without importing them.
                **(
                    {
                        "hybrid_board_candidates": [
                            list(b)
                            for b in merge_native_boards(
                                [extract_native_boards(snapshot, "omaha") for snapshot in snapshots]
                            )
                        ]
                    }
                    if family == "drawmaha"
                    else {}
                ),
                "native_stud_cards": native_stud_cards,
                "native_stud_forced_bets": native_stud_forced_bets,
                "native_stud_betting_structure": native_stud_betting_structure,
                "native_stud_accounting": native_stud_accounting,
                "native_seat_ledger": native_seat_ledger,
                "native_hero_hole_cards": native_hero_hole_cards,
                "native_game": native_game,
                "showdown": showdown,
                "raw_refs": [raw_ref],
                "metadata": {
                    "adapter": "swc_native",
                    **(
                        {"unannounced_game_evidence": _native_unannounced_game_evidence(snapshots, steps)}
                        if base == "unknown"
                        else {}
                    ),
                    **(
                        {
                            "board_private_cards_complete": (
                                local_player is None
                                or local_player
                                not in _native_hand_participants(
                                    {"actions": canonical_actions, "collections": collections}
                                )
                                or native_hero_hole_cards is not None
                            )
                        }
                        if board_game
                        else {}
                    ),
                    **(
                        {
                            "draw_private_cards_complete": (
                                local_player is None
                                or local_player not in {a["player"] for a in action_evidence}
                                or any(c["player"] == local_player and c["street"] == "DEAL" for c in draw_cards)
                            )
                        }
                        if supported_draw
                        else {}
                    ),
                    "state_model": "snapshot",
                    "money_unit": "room_native_integer",
                    "player_funds_field": "native_seat_funds_amount",
                    "action_reconstruction": {
                        "status": "complete" if canonical_actions else "incomplete",
                        "source": "swc_native_exact_settlement_conservation",
                    },
                    "importability": importability,
                },
            }
        )
        # A completed preceding hand can provide a balance baseline for an
        # unannounced ante in the next hand at this table.
        if any(event["text"] == "Hand complete" for event in dealer_events):
            previous_balances[table_id] = {
                p.name: p.stack_units for p in snapshots[-1].players if p.stack_units is not None
            }
        else:
            previous_balances.pop(table_id, None)
    add_native_starting_stacks(hands, messages)
    promote_native_omaha_importability(hands)
    promote_native_board_importability(hands)
    promote_native_stud_importability(hands)
    promote_native_draw_importability(hands)
    return hands


def iter_capture_records(stream: BinaryIO) -> Iterator[NativeCaptureRecord]:
    """Yield complete records and reject corrupt/truncated archives."""
    while True:
        header = stream.read(_HEADER.size)
        if not header:
            return
        if len(header) != _HEADER.size:
            raise ValueError("truncated SwC native capture header")
        magic, version, direction, source_id, peer_port, connection_id, size, timestamp_us = _HEADER.unpack(header)
        if magic != _MAGIC or version != _VERSION:
            raise ValueError("invalid SwC native capture header")
        if direction not in (0, 1):
            raise ValueError("invalid SwC native capture direction")
        if size > _MAX_PAYLOAD:
            raise ValueError("SwC native capture payload is too large")
        payload = stream.read(size)
        if len(payload) != size:
            raise ValueError("truncated SwC native capture payload")
        yield NativeCaptureRecord(
            captured_at=datetime.fromtimestamp(timestamp_us / 1_000_000, tz=UTC),
            direction="received" if direction == 0 else "sent",
            peer_port=peer_port,
            payload=payload,
            connection_id=connection_id,
            source_id=source_id,
        )


def read_records_since(
    path: Path,
    offset: int,
    *,
    on_restart: Callable[[], None] | None = None,
) -> tuple[list[NativeCaptureRecord], int]:
    """Read the complete records appended to ``path`` after ``offset``.

    Tailing a live archive differs from reading a finished one in two ways, and
    ``iter_capture_records`` handles neither. The client appends while it plays,
    so the tail is routinely a half-written record -- raising there discards
    every hand read in the same pass. And re-reading from byte zero on each poll
    re-parses the whole session, which grows without bound.

    Records are self-delimiting (fixed header, declared payload length), so a
    record boundary is a safe resume point: stop at the first incomplete record
    and report the offset of the last complete one. A file shorter than
    ``offset`` has been rotated or truncated, so reading restarts from zero.

    ``on_restart`` is called when that happens, before anything is read. A caller
    that carries decode state across calls needs to hear about it: the bytes at
    offset zero are a different stream from the one it was part-way through, and
    only this function knows the restart happened. The check and the callback sit
    together deliberately -- a caller comparing sizes itself would miss a
    truncation that landed between its own stat and this one.

    Returns the records read and the offset to resume from.
    """
    try:
        size = path.stat().st_size
    except OSError:
        return [], offset

    if size < offset:
        log.info("SwC capture archive shrank (%d < %d); restarting from the beginning", size, offset)
        offset = 0
        if on_restart is not None:
            on_restart()
    if size == offset:
        return [], offset

    records: list[NativeCaptureRecord] = []
    with path.open("rb") as stream:
        stream.seek(offset)
        while True:
            header = stream.read(_HEADER.size)
            if len(header) != _HEADER.size:
                break  # partial record at the tail; resume here next time
            magic, version, direction, source_id, peer_port, connection_id, payload_size, timestamp_us = _HEADER.unpack(
                header
            )
            if magic != _MAGIC or version != _VERSION or direction not in (0, 1) or payload_size > _MAX_PAYLOAD:
                raise ValueError("invalid SwC native capture header")
            payload = stream.read(payload_size)
            if len(payload) != payload_size:
                break  # payload still being written
            records.append(
                NativeCaptureRecord(
                    captured_at=datetime.fromtimestamp(timestamp_us / 1_000_000, tz=UTC),
                    direction="received" if direction == 0 else "sent",
                    peer_port=peer_port,
                    payload=payload,
                    connection_id=connection_id,
                    source_id=source_id,
                )
            )
            offset += _HEADER.size + payload_size

    return records, offset


def inspect_archive(path: Path) -> int:
    count = 0
    total = 0
    directions: Counter[str] = Counter()
    with path.open("rb") as stream:
        for record in iter_capture_records(stream):
            count += 1
            total += len(record.payload)
            directions[record.direction] += 1
            print(
                f"{record.captured_at.isoformat()} {record.direction:<8} "
                f"port={record.peer_port} bytes={len(record.payload)}"
            )
    print(f"records={count} plaintext_bytes={total} received={directions['received']} sent={directions['sent']}")
    if not directions["sent"]:
        print("warning=no outbound plaintext; client actions may be absent from this archive")
    return count


def print_dealer_history(path: Path) -> int:
    messages = read_dealer_history(path)
    for dealer in messages:
        print(f"{dealer.timestamp} table={dealer.table_id} Dealer: {dealer.text}")
    print(f"dealer_messages={len(messages)}")
    return len(messages)


def print_session_summary(path: Path) -> int:
    with path.open("rb") as stream:
        messages = list(iter_protocol_messages(iter_capture_records(stream)))
    hands = summarize_native_hands(messages)
    for hand in hands:
        print(
            f"table={hand.table_id} name={hand.table_name or '<unknown>'!r} "
            f"family={hand.family} tournament={hand.tournament_id} "
            f"hand={hand.hand_id} snapshots={hand.snapshot_count} rounds={list(hand.rounds)} "
            f"players={list(hand.players)}"
        )
    print(f"native_messages={len(messages)} hands={len(hands)}")
    return len(hands)


def print_outbound_summary(path: Path) -> int:
    """Summarize outbound protocol coverage without printing credential payloads."""
    with path.open("rb") as stream:
        messages = list(iter_protocol_messages(iter_capture_records(stream), include_outbound=True))
    outbound = [message for message in messages if message.direction == "sent"]
    incoming = [message for message in messages if message.direction == "received"]
    login_names = {name for message in outbound if (name := extract_native_outbound_login_name(message)) is not None}
    hands = normalize_native_hands(incoming, raw_ref=str(path.expanduser().resolve()))
    roster_names = {player["name"] for hand in hands for player in hand["players"]}
    seated_names = sorted(login_names & roster_names)
    type_counts = Counter(
        int.from_bytes(message.payload[:2], "little") for message in outbound if len(message.payload) >= 2
    )
    print(
        f"outbound_messages={len(outbound)} login_names={','.join(sorted(login_names)) or 'unknown'} "
        f"seated_names={','.join(seated_names) or 'none'} hands={len(hands)}"
    )
    print("outbound_types=" + (",".join(f"{code}:{count}" for code, count in sorted(type_counts.items())) or "none"))
    return len(outbound)


def print_stack_history(path: Path) -> int:
    """Print opaque native player-funds changes for correlation only."""
    with path.open("rb") as stream:
        messages = list(iter_protocol_messages(iter_capture_records(stream)))
    table_infos = {
        table_info.table_id: table_info
        for message in messages
        if (table_info := extract_table_info(message)) is not None
    }
    table_ids = set(table_infos)
    previous_by_table: dict[int, NativeGameStateSnapshot] = {}
    count = 0
    for message in messages:
        snapshot = extract_game_state(message, table_ids)
        if snapshot is None or table_infos[snapshot.table_id].family not in {"holdem", "omaha"}:
            continue
        previous = previous_by_table.get(snapshot.table_id)
        if previous:
            for transition in diff_game_states(previous, snapshot):
                print(
                    f"table={transition.table_id} hand={transition.hand_id} "
                    f"round={transition.round_number} player={transition.player_name!r} "
                    f"raw_funds={transition.previous_stack}->{transition.current_stack} "
                    f"raw_delta={transition.delta:+d}"
                )
                count += 1
        previous_by_table[snapshot.table_id] = snapshot
    print(f"stack_transitions={count}")
    return count


def print_animation_events(path: Path) -> int:
    """Print animation events beside opaque player-funds changes."""
    with path.open("rb") as stream:
        messages = list(iter_protocol_messages(iter_capture_records(stream)))
    table_infos = {
        table_info.table_id: table_info
        for message in messages
        if (table_info := extract_table_info(message)) is not None
    }
    table_ids = set(table_infos)
    previous_by_table: dict[int, NativeGameStateSnapshot] = {}
    count = 0
    for message_index, message in enumerate(messages):
        snapshot = extract_game_state(message, table_ids)
        if snapshot is None:
            continue
        previous = previous_by_table.get(snapshot.table_id)
        transitions = diff_game_states(previous, snapshot) if previous else ()
        events = extract_native_animation_events(message, table_ids)
        if events:
            rendered_events = ", ".join(
                (
                    f"type={event.type_code} action={event.action_code} funds={event.funds} "
                    f"seat={event.seat_idx} raw={event.raw_payload.hex()}"
                )
                for event in events
            )
            rendered_transitions = ", ".join(
                f"{transition.player_name}:{transition.delta:+d}" for transition in transitions
            )
            print(
                f"message={message_index} table={snapshot.table_id} hand={snapshot.hand_id} "
                f"round={snapshot.round_number} events=[{rendered_events}] "
                f"raw_funds_deltas=[{rendered_transitions}]"
            )
            count += len(events)
        previous_by_table[snapshot.table_id] = snapshot
    print(f"animation_events={count}")
    return count


def print_normalized_hands(path: Path) -> int:
    with path.open("rb") as stream:
        messages = list(iter_protocol_messages(iter_capture_records(stream), include_outbound=True))
    hands = normalize_native_hands(messages, raw_ref=str(path.expanduser().resolve()))
    print(json.dumps(hands, indent=2, sort_keys=True))
    return len(hands)


def summarize_native_game_evidence(hands: list[dict]) -> dict:
    """Aggregate capture readiness without player, table or hand identifiers."""
    games: dict[str, Counter] = {}
    for hand in hands:
        category = hand["game"]["category"]
        counts = games.setdefault(category, Counter())
        audit = hand["metadata"].get("importability") or {}
        counts["hands"] += 1
        counts["importable"] += int(native_hand_is_publicly_importable(hand))
        counts["dealer_complete"] += int(bool(audit.get("dealer_hand_complete")))
        counts["draw_announcements"] += len(hand.get("native_draws") or ())
        counts["multiple_recipients"] += int(len({c["player"] for c in hand.get("collections") or ()}) > 1)
        if "hybrid_board_candidates" in hand:
            counts["full_board_candidates"] += int(any(len(b) == 5 for b in hand["hybrid_board_candidates"]))
        evidence = hand["metadata"].get("unannounced_game_evidence") or {}
        for size in evidence.get("shown_card_counts", ()):
            counts[f"shown_{size}_card_hands"] += 1
        if evidence.get("board_candidate_sizes"):
            counts["board_candidate_hands"] += 1
    return {category: dict(sorted(counts.items())) for category, counts in sorted(games.items())}


def print_native_game_evidence(path: Path) -> int:
    """Print aggregate evidence, including from an archive still being written."""
    if not path.is_file():
        raise FileNotFoundError(path)
    records, _ = read_records_since(path, 0)
    messages = NativeProtocolStream().feed(records)
    hands = normalize_native_hands(messages, raw_ref="local")
    print(json.dumps(summarize_native_game_evidence(hands), indent=2, sort_keys=True))
    return len(hands)


def print_importability_audit(path: Path) -> int:
    """Print one compact evidence-completeness record per captured hand."""
    with path.open("rb") as stream:
        messages = list(iter_protocol_messages(iter_capture_records(stream), include_outbound=True))
    hands = normalize_native_hands(messages, raw_ref=str(path.expanduser().resolve()))
    for hand in hands:
        audit = hand["metadata"]["importability"]
        unresolved = ",".join(f"{name}:{count}" for name, count in audit["unresolved_by_action"].items()) or "none"
        unresolved_streets = (
            ",".join(f"{name}:{count}" for name, count in audit["unresolved_betting_by_street"].items()) or "none"
        )
        print(
            f"table={hand['table_id']} hand={hand['hand_id']} game={hand['game']['category']} "
            f"native_players={audit['resolved_native_type_9_player_count']}/{audit['native_type_9_event_count']} "
            f"actions={audit['resolved_poker_event_count']}/{audit['poker_event_count']} "
            f"amounts={audit['resolved_action_amount_count']}/{audit['resolved_action_amount_total']} "
            f"bounded={audit['bounded_action_amount_count']} "
            f"unresolved={unresolved} forced={audit['unresolved_forced_bet_event_count']} "
            f"betting={audit['unresolved_betting_event_count']} streets={unresolved_streets} "
            f"blinds={int(audit['has_small_blind'])}/{int(audit['has_big_blind'])} "
            f"collection={int(audit['has_collection'])} started={int(audit['dealer_hand_started'])} "
            f"complete={int(audit['dealer_hand_complete'])} "
            f"conserved={int(audit['settlement_conservation_complete'])} "
            f"status={audit['status']}"
        )
    return len(hands)


def build_native_ofc_summary(hands: list[dict]) -> list[dict]:
    """Select compact OFC scoring/session fields from normalized hands."""
    return [
        {
            "table_id": hand["table_id"],
            "table_name": hand["table_name"],
            "hand_id": hand["hand_id"],
            "variant": hand["game"].get("ofc_variant", "unresolved"),
            "result": hand["ofc_result"],
            "total": hand["ofc_total"],
            "fantasy_land": hand["ofc_fantasy_land"],
            "payouts": hand["ofc_payouts"],
            "game_start": hand["ofc_game_start"],
            "game_complete": hand["ofc_game_complete"],
            "showdown_rows": hand["ofc_showdown_rows"],
        }
        for hand in hands
        if hand["game"]["category"] == "ofc"
    ]


def print_ofc_summary(path: Path) -> int:
    """Print one machine-readable OFC summary line per native hand."""
    with path.open("rb") as stream:
        messages = list(iter_protocol_messages(iter_capture_records(stream)))
    summary = build_native_ofc_summary(normalize_native_hands(messages, raw_ref=str(path.expanduser().resolve())))
    for item in summary:
        print(json.dumps(item, sort_keys=True))
    return len(summary)


def read_dealer_history(path: Path) -> list[NativeDealerMessage]:
    messages = []
    with path.open("rb") as stream:
        records = iter_capture_records(stream)
        for message in iter_protocol_messages(records):
            dealer = extract_dealer_message(message)
            if dealer:
                messages.append(dealer)
    return messages


def follow_dealer_history(path: Path, stop: threading.Event, *, poll_seconds: float = 0.25) -> None:
    """Print only dealer messages appended after this follower starts."""
    printed = 0
    try:
        printed = len(read_dealer_history(path))
    except (FileNotFoundError, ValueError):
        pass
    while not stop.wait(poll_seconds):
        try:
            messages = read_dealer_history(path)
        except (FileNotFoundError, ValueError):
            continue
        for dealer in messages[printed:]:
            print(f"[SWC] {dealer.timestamp} table={dealer.table_id} Dealer: {dealer.text}", flush=True)
        printed = len(messages)
