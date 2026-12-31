"""Explicit offline import of Poker Mavens tournament Hold'em histories."""

import contextlib
import hashlib
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import cast
from zoneinfo import ZoneInfo

from fpdb_3_legacy.external_identity_store import Backend, ExternalIdentityConflict, ExternalIdentityStore
from fpdb_3_legacy.Hand import HoldemOmahaHand
from fpdb_3_legacy.hand_admission import classify_hands
from fpdb_3_legacy.hand_provenance import (
    SourceDeclaration,
    SourceKind,
    eligible_for_statistics,
    resolve_provenance,
    store_hand_provenance,
)
from fpdb_3_legacy.parse_logging import private_parse_logging
from fpdb_3_legacy.poker_mavens_hand import populate_mavens_holdem
from fpdb_3_legacy.poker_mavens_identity import MavensIdentityPlanner
from fpdb_3_legacy.poker_mavens_text import UnsupportedMavensGame, read_mavens_file, read_mavens_header


@dataclass(frozen=True)
class MavensImportResult:
    stored: int
    duplicates: int
    conflicts: int
    invalid: int
    # Complete hands of another game or format version, rejected by name.
    unsupported: int = 0


@contextlib.contextmanager
def _identity_store(db):
    backend = cast(Backend, {db.SQLITE: "sqlite", db.PGSQL: "postgresql", db.MYSQL_INNODB: "mysql"}[db.backend])
    cursor = db.get_cursor()
    foreign_keys = None
    if backend == "sqlite":
        if db.connection.in_transaction:
            raise RuntimeError("Poker Mavens import requires a clean SQLite transaction")
        cursor.execute("PRAGMA foreign_keys")
        foreign_keys = bool(cursor.fetchone()[0])
        if not foreign_keys:
            cursor.execute("PRAGMA foreign_keys=ON")
    try:
        yield ExternalIdentityStore(db.connection, backend)
    finally:
        if foreign_keys is False:
            cursor.execute("PRAGMA foreign_keys=OFF")
        cursor.close()


def _parse_record(config, record, *, server_timezone, buyin_currency, max_seats, server_scope, native_declared):
    header = read_mavens_header(record.text, tournament=record.tournament)
    if header.unsupported_reason:
        raise UnsupportedMavensGame(header.unsupported_reason)
    if not header.supported or header.tournament is None:
        raise ValueError("Unsupported or unscoped Poker Mavens hand")
    if not 2 <= max_seats <= 10 or any(seat > max_seats for seat, _, _ in header.seats):
        raise ValueError("Invalid Poker Mavens table size")
    if not buyin_currency or not isinstance(buyin_currency, str):
        raise ValueError("An explicit buy-in currency is required")
    game = {"type": "tour", "base": "hold", "category": "holdem", "limitType": "nl",
            "sb": str(header.small_blind), "bb": str(header.big_blind), "ante": header.ante,
            "currency": "T$", "maxSeats": max_seats}
    hand = HoldemOmahaHand(config, None, "PokerMavens", game, record.text, builtFrom="HTTP_CAPTURE")
    populate_mavens_holdem(hand, record.text, server_timezone=server_timezone, tournament=record.tournament)
    hand.maxseats = max_seats
    if any(value * 100 != (value * 100).to_integral_value() for value in (header.buyin, header.fee)):
        raise ValueError("Poker Mavens buy-in exceeds database precision")
    hand.buyin, hand.fee = int(header.buyin * 100), int(header.fee * 100)
    hand.buyinCurrency = buyin_currency
    hand.rake = Decimal(0)
    hand.totalPot()
    declaration = SourceDeclaration("PokerMavens", SourceKind.NATIVE, network=server_scope) if native_declared else None
    hand.source_provenance = resolve_provenance(
        text_format="PokerMavens", header_room="PokerMavens", declaration=declaration
    )
    return hand, header


def import_mavens_file(importer, path, *, server_scope, server_timezone, buyin_currency, max_seats,
                       native_declared=False):
    """Import one local file. The caller supplies server identity and time zone.

    Only an explicit native declaration enables statistical caches. The caller
    owns the importer and its connection. No HUD notifications are sent.
    """
    if not isinstance(server_scope, str) or not server_scope.strip():
        raise ValueError("An explicit Poker Mavens server scope is required")
    if not isinstance(max_seats, int) or isinstance(max_seats, bool) or not 2 <= max_seats <= 10:
        raise ValueError("An explicit table size from 2 to 10 is required")
    if not isinstance(buyin_currency, str) or not buyin_currency.strip():
        raise ValueError("An explicit buy-in currency is required")
    ZoneInfo(server_timezone)
    with private_parse_logging():
        return _import_file(importer, Path(path), server_scope, server_timezone, buyin_currency, max_seats, native_declared)


def _import_file(importer, path, server_scope, server_timezone, buyin_currency, max_seats, native_declared):
    db = importer.database
    records = read_mavens_file(path.read_text(encoding="utf-8-sig"))
    candidates = []
    invalid = unsupported = 0
    for record in records:
        try:
            candidates.append(_parse_record(
                importer.config, record, server_timezone=server_timezone, buyin_currency=buyin_currency,
                max_seats=max_seats, server_scope=server_scope, native_declared=native_declared,
            ))
        except UnsupportedMavensGame:
            unsupported += 1
        except ValueError:
            invalid += 1
    if not candidates:
        return MavensImportResult(0, 0, 0, invalid, unsupported)
    site_id = importer.config.get_site_id("PokerMavens")
    conflicts = 0
    plans = {}
    with _identity_store(db) as store, db.hand_admission_guard(), db.transaction():
        next_id = db.lock_hand_admission()
        planner = MavensIdentityPlanner(store, site_id, server_scope=server_scope)
        hands = []
        for hand, header in candidates:
            try:
                hand_id, tourney_id = planner.plan(header)
            except ExternalIdentityConflict:
                conflicts += 1
                continue
            hand.handid, hand.tourNo = hand_id.number, tourney_id.number
            plans[id(hand)] = hand_id, tourney_id
            hands.append(hand)
        existing = db.stored_hand_identities(hands)
        hands, duplicates, other_conflicts = classify_hands(hands, existing)
        conflicts += other_conflicts
        if not hands:
            return MavensImportResult(0, duplicates, conflicts, invalid, unsupported)
        _store_hands(db, path, hands, plans, planner, next_id)
    return MavensImportResult(len(hands), duplicates, conflicts, invalid, unsupported)


def _file_id(db, path):
    # Technical bookkeeping never contains the source path.
    file_name = "mavens-" + hashlib.sha256(str(path.absolute()).encode()).hexdigest()
    existing = db.get_id(file_name)
    if existing:
        return existing
    now = datetime.now()
    return db.storeFile([file_name, "PokerMavens", now, now, 0, 0, 0, 0, 0, 0, 0, False])


def _store_hands(db, path, hands, plans, planner, next_id):
    file_id = _file_id(db, path)
    db.resetBulkCache()
    with db.tourney_lookups_for_file():
        for hand in hands:
            hand.prepInsert(db)
    for hand in hands:
        hand.assembleHand()
    db.preload_duplicate_check(hands)
    statistical = [hand for hand in hands if eligible_for_statistics(hand)]
    for hand in hands:
        next_id = hand.getHandId(db, next_id)
        if eligible_for_statistics(hand):
            hand.updateSessionsCache(db, None, hand is statistical[-1])
        hand.insertHands(db, file_id, hand is hands[-1])
    for hand in hands:
        hand_id, tourney_id = plans[id(hand)]
        planner.bind(hand_id, hand.dbid_hands)
        planner.bind(tourney_id, hand.tourneyId)
    for hand in statistical:
        last = hand is statistical[-1]
        hand.updateCardsCache(db, None, last)
        hand.updatePositionsCache(db, None, last)
        hand.updateHudCache(db, last)
    for hand in hands:
        _store_hand_details(db, hand, hand is hands[-1], bool(statistical and hand is statistical[-1]))
    store_hand_provenance(db, hands)


def _store_hand_details(db, hand, last, last_statistical):
    hand.insertHandsPlayers(db, last)
    if eligible_for_statistics(hand):
        hand.insertPlayerAutoNotes(db, last_statistical)
    hand.updateTourneyResults(db)
    hand.insertHandsActions(db, last)
    hand.insertHandsStove(db, last)
    hand.insertHandsSituations(db, last)
    hand.insertHandStates(db, last)
    hand.insertHandsShowdown(db, last)
    hand.insertHandsCashout(db, last)
