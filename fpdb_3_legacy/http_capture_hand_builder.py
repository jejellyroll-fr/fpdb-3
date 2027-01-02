"""Bridge from normalized HTTP capture envelopes toward Hand.py objects."""

from __future__ import annotations

import datetime
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from decimal import Decimal
from io import StringIO
from typing import Any

from fpdb_3_legacy.http_capture_importability import ImportabilityDecision, evaluate_capture_importability
from fpdb_3_legacy.loggingFpdb import get_logger

log = get_logger("http_capture")


class CaptureNotImportableError(ValueError):
    """Raised when a normalized capture cannot truthfully become a Hand.py hand."""


@dataclass(frozen=True)
class HandBuildPlan:
    """Describes which Hand.py class should eventually receive an importable capture."""

    hand_class: str
    base: str
    category: str
    decision: ImportabilityDecision

    def to_dict(self) -> dict[str, Any]:
        return {
            "hand_class": self.hand_class,
            "base": self.base,
            "category": self.category,
            "importability": self.decision.to_dict(),
        }


class HttpCaptureHandConfig:
    """Small config adapter for constructing Hand.py instances outside Importer."""

    def __init__(self, site_ids: dict[str, int] | None = None, import_parameters: dict[str, Any] | None = None) -> None:
        self.site_ids = site_ids or {}
        self.import_parameters = {
            "saveActions": True,
            "callFpdbHud": False,
            "cacheSessions": False,
            "publicDB": False,
        }
        if import_parameters:
            self.import_parameters.update(import_parameters)

    def get_import_parameters(self) -> dict[str, Any]:
        return dict(self.import_parameters)

    def get_site_id(self, sitename: str) -> int:
        return self.site_ids.get(sitename, self.site_ids.get("default", 1))


class HttpCaptureHHC:
    """Minimal HandHistoryConverter-like object used for HTTP capture hands."""

    def __init__(self, in_path: str = "http-capture") -> None:
        self.in_path = in_path


HAND_CLASS_BY_BASE = {
    "hold": "HoldemOmahaHand",
    "draw": "DrawHand",
    "stud": "StudHand",
}

ACTION_METHOD_BY_TYPE = {
    "ante": "addAnte",
    "small blind": "addBlind",
    "big blind": "addBlind",
    "straddle": "addBlind",
    "secondsb": "addBlind",
    "both": "addBlind",
    "calls": "addCall",
    "bets": "addBet",
    "raises": "addRaiseTo",
    "completes": "addComplete",
    "folds": "addFold",
    "checks": "addCheck",
    "collects": "addCollectPot",
    "bringin": "addBringIn",
    "bring-in": "addBringIn",
    "discards": "addDiscard",
    "stands pat": "addStandsPat",
    "uncalled": "addUncalled",
}

HAND_CLASS_IMPORTS = {
    "HoldemOmahaHand": "HoldemOmahaHand",
    "DrawHand": "DrawHand",
    "StudHand": "StudHand",
}


def plan_hand_build(hand_data: dict[str, Any]) -> HandBuildPlan:
    """Return the Hand.py target class for an importable capture, or raise."""

    decision = evaluate_capture_importability(hand_data)
    game = hand_data.get("game", {})
    base = game.get("base") or hand_data.get("gametype", {}).get("base")
    category = game.get("category") or hand_data.get("gametype", {}).get("category")
    hand_class = HAND_CLASS_BY_BASE.get(base)

    reasons = list(decision.reasons)
    if not hand_class:
        reasons.append(f"no Hand.py builder for base '{base}'")

    if reasons:
        raise CaptureNotImportableError("; ".join(reasons))

    assert hand_class is not None
    return HandBuildPlan(hand_class=hand_class, base=base, category=category, decision=decision)


def build_hand_input(hand_data: dict[str, Any]) -> dict[str, Any]:
    """Return a Hand.py-oriented projection for an importable normalized capture."""

    plan = plan_hand_build(hand_data)
    return {
        "hand_class": plan.hand_class,
        "site": hand_data.get("site"),
        "hand_id": hand_data.get("hand_id"),
        "table_id": hand_data.get("table_id"),
        "table_name": hand_data.get("table_name"),
        "gametype": hand_data.get("gametype", {}),
        "players": hand_data.get("players", []),
        "streets": hand_data.get("streets", {}),
        "actions": hand_data.get("actions", []),
        "steps": hand_data.get("steps", []),
        "showdown": hand_data.get("showdown"),
        "collections": hand_data.get("collections", []),
        "operations": build_hand_operations(hand_data),
    }


def _players_involved(hand_data: dict[str, Any]) -> set[str]:
    """Names that actually took part in the hand.

    The capture lists every *seated* player, dealt or not (it reads the table's
    seat snapshot), so someone sitting out a hand was still recorded as having
    played it: their hand count was inflated and every per-hand stat was diluted
    by hands they were never in. A player took part when they were dealt cards,
    acted (a fold counts), or collected a pot.
    """
    involved: set[str] = set()
    for entry in _iter_hole_cards(hand_data):
        if entry.get("cards") and entry.get("player"):
            involved.add(entry["player"])
    for action in hand_data.get("actions", []):
        if action.get("player"):
            involved.add(action["player"])
    for collection in _iter_collections(hand_data):
        if collection.get("player"):
            involved.add(collection["player"])
    return involved


def _seat_number(seat_idx: Any) -> Any:
    """One envelope seat index as the seat number the rest of fpdb uses.

    ``seat_idx`` is a 0-based index into the capture's seat array; every other
    site numbers seats from 1, and so does the rest of fpdb. Passing the raw
    index through gave the first player seat 0, which the HUD's ``if seat:``
    occupancy check reads as empty -- that player silently got no stat panel
    while everyone else did.

    Every seat the envelope names goes through here, players and button alike,
    so that the two cannot drift apart: a button left in the envelope's own
    numbering pointed at a seat nobody held, and ``DerivedStats._pt4_ring_code``
    then fell back to the first occupied seat and derived every position from
    there.
    """
    return seat_idx + 1 if isinstance(seat_idx, int) else seat_idx


def build_hand_operations(hand_data: dict[str, Any]) -> list[dict[str, Any]]:
    """Translate normalized capture data into an ordered Hand.py operation plan."""

    operations: list[dict[str, Any]] = []

    # Seat every player who was actually in the hand. When nothing at all could
    # be attributed (a capture with no cards, actions or collections), keep the
    # previous behaviour rather than emitting a hand with no players.
    involved = _players_involved(hand_data)
    for player in hand_data.get("players", []):
        name = player.get("name")
        if involved and name and name not in involved:
            continue
        operations.append(
            {
                "method": "addPlayer",
                "args": [
                    _seat_number(player.get("seat_idx")),
                    player.get("name"),
                    str(player.get("starting_stack", 0)),
                ],
                "source": "players",
            }
        )

    operations.extend(_build_card_operations(hand_data))

    for action in hand_data.get("actions", []):
        action_type = action.get("type")
        method = ACTION_METHOD_BY_TYPE.get(action_type)
        if not method:
            operations.append(
                {"method": None, "source": "actions", "action": action, "reason": "unsupported action type"}
            )
            continue

        if method == "addBlind":
            operations.append(
                {
                    "method": method,
                    "args": [action.get("player"), action_type, str(action.get("amount", "0"))],
                    "source": "actions",
                }
            )
        elif method == "addAnte":
            operations.append(
                {
                    "method": method,
                    "args": [action.get("player"), str(action.get("amount", "0"))],
                    "source": "actions",
                }
            )
        elif method in {"addRaiseTo", "addComplete"}:
            operations.append(
                {
                    "method": method,
                    "args": [
                        action.get("street"),
                        action.get("player"),
                        str(action.get("to", action.get("amount", "0"))),
                    ],
                    "source": "actions",
                }
            )
        elif method in {"addCall", "addBet"}:
            operations.append(
                {
                    "method": method,
                    "args": [action.get("street"), action.get("player"), str(action.get("amount", "0"))],
                    "source": "actions",
                }
            )
        elif method in {"addFold", "addCheck", "addStandsPat"}:
            operations.append(
                {
                    "method": method,
                    "args": [action.get("street"), action.get("player")],
                    "source": "actions",
                }
            )
        elif method == "addCollectPot":
            operations.append(
                {
                    "method": method,
                    "args": [action.get("player"), str(action.get("pot", action.get("amount", "0")))],
                    "source": "actions",
                }
            )
        elif method == "addBringIn":
            operations.append(
                {
                    "method": method,
                    "args": [action.get("player"), str(action.get("amount", "0"))],
                    "source": "actions",
                }
            )
        elif method == "addDiscard":
            cards = action.get("cards") or []
            operations.append(
                {
                    "method": method,
                    "args": [action.get("street"), action.get("player"), str(action.get("num", len(cards))), cards],
                    "source": "actions",
                }
            )
        elif method == "addUncalled":
            operations.append(
                {
                    "method": method,
                    "args": [action.get("street"), action.get("player"), str(action.get("amount", "0"))],
                    "source": "actions",
                }
            )

    for collection in _iter_collections(hand_data):
        operations.append(
            {
                "method": "addCollectPot",
                "args": [collection.get("player"), str(collection.get("pot", "0"))],
                "source": collection.get("source", "collections"),
            }
        )

    return operations


def _build_card_operations(hand_data: dict[str, Any]) -> list[dict[str, Any]]:
    """Create Hand.py card operations from canonical board and hole-card fields."""

    operations: list[dict[str, Any]] = []
    game = hand_data.get("game", {})
    base = game.get("base") or hand_data.get("gametype", {}).get("base")

    for street, cards in _board_streets(hand_data).items():
        operations.append({"method": "setCommunityCards", "args": [street, cards], "source": "community"})

    for entry in _iter_hole_cards(hand_data):
        player = entry.get("player")
        street = entry.get("street") or _default_hole_street(base, hand_data)
        open_cards = entry.get("open") or []
        closed_cards = entry.get("closed") or entry.get("cards") or []
        shown = bool(entry.get("shown", False))
        mucked = bool(entry.get("mucked", False))
        dealt = bool(entry.get("dealt", False))
        if base == "stud":
            operations.append(
                {
                    "method": "addPlayerCards",
                    "args": [player, street],
                    "kwargs": {"open": open_cards, "closed": closed_cards},
                    "source": "holecards",
                }
            )
        else:
            operations.append(
                {
                    "method": "addHoleCards",
                    "args": [street, player],
                    "kwargs": {
                        "open": open_cards,
                        "closed": closed_cards,
                        "shown": shown,
                        "mucked": mucked,
                        "dealt": dealt,
                    },
                    "source": "holecards",
                }
            )

    return operations


def _board_streets(hand_data: dict[str, Any]) -> dict[str, list[str]]:
    """Board streets for Hand.setCommunityCards, including run-it/double boards.

    A single board keeps the plain ``FLOP``/``TURN``/``RIVER`` streets. When the
    capture carries several boards (run-it-twice or a bomb-pot double board), the
    first board stays on the base streets (so ``Hands.boardcard1..5`` and single
    board rendering are unchanged) and each extra board is stored on suffixed
    streets ``FLOP2``/``TURN2``/``RIVER2`` ... which ``DerivedStats`` encodes into
    the ``Boards`` table.
    """
    boards = hand_data.get("boards")
    if not isinstance(boards, list) or len(boards) <= 1:
        return _community_cards_by_street(hand_data)

    streets: dict[str, list[str]] = {}
    community = hand_data.get("community")
    if isinstance(community, dict) and community.get("PREFLOP"):
        streets["PREFLOP"] = list(community["PREFLOP"])
    for index, board in enumerate(boards):
        if not isinstance(board, dict):
            continue
        suffix = "" if index == 0 else str(index + 1)
        for street in ("FLOP", "TURN", "RIVER"):
            cards = board.get(street)
            if cards:
                streets[f"{street}{suffix}"] = list(cards)
    return streets


def _community_cards_by_street(hand_data: dict[str, Any]) -> dict[str, list[str]]:
    community = hand_data.get("community")
    if isinstance(community, dict):
        return {street: list(cards) for street, cards in community.items() if cards}

    board = hand_data.get("board")
    if not board and hand_data.get("steps"):
        board = hand_data["steps"][-1].get("board")
    board = list(board or [])
    if not board:
        return {}

    streets: dict[str, list[str]] = {}
    if len(board) >= 3:
        streets["FLOP"] = board[:3]
    if len(board) >= 4:
        streets["TURN"] = [board[3]]
    if len(board) >= 5:
        streets["RIVER"] = [board[4]]
    return streets


def _iter_hole_cards(hand_data: dict[str, Any]) -> list[dict[str, Any]]:
    entries = []
    for entry in hand_data.get("holecards", []):
        entries.append(dict(entry))

    for player in hand_data.get("players", []):
        cards = player.get("cards") or player.get("hole_cards")
        if cards:
            entries.append({"player": player.get("name"), "cards": cards, "dealt": player.get("dealt", True)})

    if not entries and hand_data.get("steps"):
        placed = hand_data["steps"][-1].get("placed", {})
        for player, data in placed.items():
            cards = data.get("cards") if isinstance(data, dict) else None
            if cards:
                entries.append({"player": player, "cards": cards, "dealt": True})
    return entries


def _default_hole_street(base: str | None, hand_data: dict[str, Any]) -> str:
    streets = hand_data.get("streets", {})
    hole_streets = streets.get("holeStreets") or []
    if hole_streets:
        return hole_streets[0]
    if base == "draw":
        return "DEAL"
    if base == "stud":
        return "THIRD"
    return "PREFLOP"


def _iter_collections(hand_data: dict[str, Any]) -> list[dict[str, Any]]:
    """Return normalized pot collections from known envelope locations."""

    collections = []
    for collection in hand_data.get("collections", []):
        collections.append(
            {
                "player": collection.get("player") or collection.get("name"),
                "pot": collection.get(
                    "pot",
                    collection.get("amount", collection.get("amount_native", collection.get("collected", "0"))),
                ),
                "source": "collections",
            }
        )

    showdown = hand_data.get("showdown") or {}
    for collection in showdown.get("collections", []):
        collections.append(
            {
                "player": collection.get("player") or collection.get("name"),
                "pot": collection.get(
                    "pot",
                    collection.get("amount", collection.get("amount_native", collection.get("collected", "0"))),
                ),
                "source": "showdown.collections",
            }
        )
    return collections


def validate_hand_operations(operations: list[dict[str, Any]]) -> list[str]:
    """Return validation errors for a Hand.py operation plan."""

    errors = []
    # Who already holds each seat, so a second claim on it is reported here.
    # Hand.addPlayer raises FpdbHandPartial on a repeat seat *while building*,
    # and the live capture path treats an exception from the build as a
    # transient failure and offers the hand again -- forever, since nothing
    # about the hand can change. Two unresolved seats (both ``None``) are the
    # way that happens: seat evidence comes from the deal and can be missing
    # for everyone at once. Refused here, the same hand is a plain
    # CaptureNotImportableError and retires on the retry budget like any other
    # capture the importer cannot use.
    seat_holders: dict[Any, Any] = {}
    for index, operation in enumerate(operations, start=1):
        method = operation.get("method")
        args = operation.get("args", [])
        if not method:
            errors.append(f"operation {index}: missing Hand.py method")
            continue
        if method == "addPlayer":
            if len(args) < 3 or args[1] in (None, ""):
                errors.append(f"operation {index}: addPlayer requires seat, name, chips")
            elif not isinstance(args[0], int):
                errors.append(f"operation {index}: addPlayer has no resolved seat for '{args[1]}'")
            elif args[0] in seat_holders:
                errors.append(f"operation {index}: seat {args[0]} is already held by '{seat_holders[args[0]]}'")
            else:
                seat_holders[args[0]] = args[1]
        elif method in {"addCall", "addBet", "addRaiseTo", "addComplete", "addFold", "addCheck", "addStandsPat"}:
            if len(args) < 2 or args[0] in (None, "", "UNKNOWN") or args[1] in (None, ""):
                errors.append(f"operation {index}: {method} requires street and player")
        elif method in {"addBlind", "addAnte", "addCollectPot"}:
            if len(args) < 2 or args[0] in (None, ""):
                errors.append(f"operation {index}: {method} requires player")
        elif method == "setCommunityCards":
            if len(args) < 2 or args[0] in (None, "", "UNKNOWN"):
                errors.append(f"operation {index}: setCommunityCards requires street and cards")
        elif method in {"addHoleCards", "addPlayerCards"}:
            if len(args) < 2 or args[0] in (None, "") or args[1] in (None, ""):
                errors.append(f"operation {index}: {method} requires street/player and cards")
        elif method == "addBringIn":
            if len(args) < 2 or args[0] in (None, ""):
                errors.append(f"operation {index}: addBringIn requires player")
        elif method == "addDiscard":
            if len(args) < 3 or args[0] in (None, "", "UNKNOWN") or args[1] in (None, ""):
                errors.append(f"operation {index}: addDiscard requires street, player, and count")
    return errors


def execute_hand_operations(hand: Any, operations: list[dict[str, Any]]) -> Any:
    """Apply a validated Hand.py operation plan to a Hand-like object."""

    errors = validate_hand_operations(operations)
    for index, operation in enumerate(operations, start=1):
        method_name = operation.get("method")
        if not method_name:
            continue
        if method_name == "markPotTotal":
            method = getattr(getattr(hand, "pot", None), "markTotal", None)
        else:
            method = getattr(hand, method_name, None)
        if not callable(method):
            errors.append(f"operation {index}: hand object has no callable {method_name}")

    if errors:
        raise CaptureNotImportableError("; ".join(errors))

    previous_street = None
    street_methods = {
        "addCall",
        "addBet",
        "addRaiseTo",
        "addComplete",
        "addFold",
        "addCheck",
        "addDiscard",
        "addStandsPat",
        "addUncalled",
    }

    def mark_total(street: str) -> None:
        pot = getattr(hand, "pot", None)
        mark = getattr(pot, "markTotal", None)
        if callable(mark):
            mark(street)

    for operation in operations:
        method_name = operation["method"]
        args = operation.get("args", [])
        if method_name in street_methods and args:
            street = args[0]
            if street and street != "BLINDSANTES":
                if previous_street is not None and street != previous_street:
                    mark_total(previous_street)
                previous_street = street
        elif method_name == "addCollectPot" and previous_street is not None:
            mark_total(previous_street)
            previous_street = None

        method = getattr(hand, method_name)
        method(*operation.get("args", []), **operation.get("kwargs", {}))

    if previous_street is not None:
        mark_total(previous_street)

    return hand


def build_fpdb_hand(
    hand_data: dict[str, Any],
    config: Any | None = None,
    hhc: Any | None = None,
    hand_text: str = "",
) -> Any:
    """Construct a real Hand.py hand from an importable HTTP capture envelope."""

    build_input = build_hand_input(hand_data)
    hand_class = _resolve_hand_class(build_input["hand_class"])
    config = config or HttpCaptureHandConfig()
    hhc = hhc or HttpCaptureHHC()
    gametype = _normalized_gametype(build_input["gametype"])
    hand = hand_class(
        config,
        hhc,
        build_input["site"],
        gametype,
        hand_text,
        builtFrom="HTTP_CAPTURE",
        handid=build_input["hand_id"],
    )
    hand.handid = build_input["hand_id"]
    # The name the client shows, when the capture recorded it. This is what the
    # HUD matches against a window title (getTableTitleRe) and what the hand
    # history importers store, so a capture that fell back to the numeric table
    # id put a number where every other path puts a title: the hand reached the
    # database but no HUD could find the table it belonged to. The id remains
    # the fallback -- an unnamed table still has to be identified by something.
    hand.tablename = str(build_input.get("table_name") or build_input["table_id"] or "")
    hand.maxseats = gametype.get("maxSeats")
    hand.startTime = _parse_capture_start_time(hand_data.get("timestamp"))
    hand.hero = hand_data.get("hero") or ""
    if hand_data.get("buttonpos") is not None:
        hand.buttonpos = _seat_number(hand_data["buttonpos"])
    _apply_tournament_fields(hand, hand_data)
    execute_hand_operations(hand, build_input["operations"])
    _apply_special_hand_fields(hand, hand_data)
    return hand


def _money_to_cents(value: Any, default: int = 0) -> int:
    """Money as fpdb stores it: whole cents, as an int.

    Every text converter writes ``int(100 * Decimal(amount))`` into these
    columns, and the columns are integers. The capture reports amounts the way
    the room sends them, so a buy-in of "32.0" reached Postgres verbatim and
    every hand of the session failed with "invalid input syntax for type
    bigint" -- the HUD then had no hands to show. An amount that cannot be read
    as money is worth no more than zero here, and is not worth losing the hand.
    """
    if value in (None, ""):
        return default
    try:
        return int(100 * Decimal(str(value).strip().replace(",", ".")))
    except (ArithmeticError, TypeError, ValueError):
        log.warning("Unreadable tournament amount %r; recording it as %d", value, default)
        return default


def _apply_tournament_fields(hand: Any, hand_data: dict[str, Any]) -> None:
    """Copy normalized tournament metadata onto the legacy Hand model."""
    tournament = hand_data.get("tournament")
    if hand.gametype.get("type") != "tour" or not isinstance(tournament, dict):
        return
    hand.tourNo = tournament.get("tour_no")
    hand.tourneyName = tournament.get("name")
    hand.buyin = _money_to_cents(tournament.get("buyin"))
    hand.fee = _money_to_cents(tournament.get("fee"))
    hand.level = tournament.get("level")
    hand.buyinCurrency = tournament.get("buyin_currency") or "USD"
    bounty = tournament.get("bounty")
    if bounty not in (None, "", "0", 0):
        hand.isKO = True
        hand.koBounty = _money_to_cents(bounty)


def _apply_special_hand_fields(hand: Any, hand_data: dict[str, Any]) -> None:
    """Copy run-it-twice and bomb-pot data onto the Hand object.

    The board *cards* are already placed by the operation plan; here we set the
    scalar flags DerivedStats reads at store time. ``runItTimes`` must reflect the
    real number of boards so every board is encoded into the ``Boards`` table,
    whether they come from running it twice or from a bomb-pot double board.

    Splash and EV cash-out keys were set only by CoinPoker's live capture,
    removed in #732; its text converter sets those Hand fields itself.
    """
    boards = hand_data.get("boards")
    board_count = len(boards) if isinstance(boards, list) else 0
    if board_count > 1:
        hand.runItTimes = max(int(hand_data.get("run_it_times", 1) or 1), board_count)

    bomb_pot = hand_data.get("bomb_pot")
    if bomb_pot:
        hand.bombPot = int(bomb_pot)


def render_fpdb_hand(hand: Any) -> str:
    """Return the Hand.py text rendering for replayer/parity checks."""

    output = StringIO()
    hand.totalPot()
    hand.writeHand(output)
    return output.getvalue()


def summarize_fpdb_hand(hand: Any) -> dict[str, Any]:
    """Return a small stable summary useful for HTTP capture import tests."""

    return {
        "hand_id": hand.handid,
        "site": hand.sitename,
        "table": hand.tablename,
        "gametype": dict(hand.gametype),
        "players": list(hand.players),
        "actions": {street: list(actions) for street, actions in hand.actions.items()},
        "board": {street: list(cards) for street, cards in hand.board.items() if cards},
        "holecards": dict(hand.holecards),
        "collected": list(hand.collected),
        "totalcollected": str(hand.totalcollected),
    }


def import_fpdb_hand(
    hand: Any,
    db: Any,
    file_id: int = 0,
    doinsert: bool = True,
    printtest: bool = False,
    starting_hand_id: int | None = None,
    before_commit: Callable[[Any, list[int]], None] | None = None,
) -> Any:
    """Store a built HTTP capture hand through the legacy Hand.py DB pipeline."""

    hand.prepInsert(db, printtest=printtest)
    hand.totalPot()
    hand.assembleHand()
    next_id = starting_hand_id if starting_hand_id is not None else db.nextHandId()
    hand.getHandId(db, next_id)
    # After the hand has its id, which a note is filed against, and before
    # anything durable is written. A live capture had no notes at all --
    # nothing on this path generated them -- but generating them among the
    # inserts made the cure worse: the rule engine sits on cards and actions
    # it has never been given in that shape before, and one exception left a
    # Hands row with no players and no actions behind it, which the pump never
    # revisits because it marks the hand imported before inserting it.
    decisions = _generate_aof_decisions(hand)
    notes = _generate_auto_notes(hand, db)
    # One transaction for the whole hand (#684). storeHand commits its Hands
    # row as soon as it is written unless a transaction is open, which left a
    # window where the hand was durable with no players and no actions: a
    # failure there stranded it, and the local-first worker's reconciliation
    # could push it to the server half-written, for good. Inside a transaction
    # those intermediate commits are deferred to its end.
    with _hand_transaction(db, doinsert):
        hand.updateSessionsCache(db, None, doinsert)
        hand.insertHands(db, file_id, doinsert, printtest)
        hand.updateCardsCache(db, None, doinsert)
        hand.updatePositionsCache(db, None, doinsert)
        hand.updateHudCache(db, doinsert)
        hand.updateTourneyResults(db)
        hand.insertHandsPlayers(db, doinsert, printtest)
        hand.insertHandsActions(db, doinsert, printtest)
        hand.insertHandsStove(db, doinsert)
        hand.insertHandsSituations(db, doinsert)
        hand.insertHandStates(db, doinsert)
        hand.insertHandsShowdown(db, doinsert)
        hand.insertHandsCashout(db, doinsert)
        if doinsert and getattr(hand, "drawReplacementEvidence", None):
            from fpdb_3_legacy.draw_replacement_storage import store_replacements

            store_replacements(db, [hand])
        if doinsert and before_commit is not None:
            before_commit(db, [hand.dbid_hands])
    if doinsert:
        # The hand is made durable on its own, before anything is attempted
        # for its notes. Storing them inside this transaction and letting the
        # failure through left exactly what generating them inside it did: a
        # Hands row with no players and no actions, which the pump never comes
        # back for. A PlayerAutoNotes table that is missing or briefly
        # unavailable would otherwise destroy every live hand that followed.
        # (The transaction above already committed, unless a caller's own
        # transaction encloses this one: then this is deferred to its end too.)
        db.commit()
    _store_auto_notes(db, notes, doinsert)
    hand.aof_decision_ids = _store_aof_decisions(db, decisions, doinsert)
    return hand


def _hand_transaction(db: Any, doinsert: bool) -> AbstractContextManager[Any]:
    """The database's transaction for one stored hand; nothing when it stores nothing."""
    transaction = getattr(db, "transaction", None)
    if doinsert and callable(transaction):
        return transaction()
    return nullcontext()


def _generate_aof_decisions(hand: Any) -> list:
    """Build durable AoF facts without ever putting the hand at risk."""
    try:
        from fpdb_3_legacy.autonotes_aof import extract_decisions

        decisions = extract_decisions(hand)
        hand.aof_decisions = decisions
        return decisions
    except Exception as exc:  # noqa: BLE001 - classification is subordinate to import
        print(f"[WARN] structured AoF decisions not generated: {exc}")
        return []


def _store_auto_notes(db: Any, notes: list, doinsert: bool) -> None:
    """Store the notes in their own transaction, and never at the hand's cost.

    A failure here is a database fault and stays visible in the log -- and
    repeatable, since the note can be regenerated from the hand that was
    stored. What it must not do is take the hand down with it.
    """
    try:
        db.storePlayerAutoNotes(notes, doinsert)
        if doinsert:
            db.commit()
    except Exception as exc:  # noqa: BLE001 - a note must not cost the hand
        try:
            db.rollback()
        except Exception as rollback_exc:  # noqa: BLE001 - report the first fault
            print(f"[WARN] could not roll back the note transaction: {rollback_exc}")
        # storePlayerAutoNotes buffers before writing. A permanent database
        # failure would otherwise retry every earlier failed note with every
        # new hand, growing both the buffer and the work quadratically. The
        # stored hand remains the retry source for the explicit backfill.
        pending = getattr(db, "panbulk", None)
        if isinstance(pending, list):
            pending.clear()
        print(f"[WARN] automatic notes not stored: {exc}")


def _store_aof_decisions(db: Any, decisions: list, doinsert: bool) -> list[int]:
    """Store AoF decisions after the hand, in an independent transaction."""
    if not decisions:
        return []
    try:
        decision_ids = db.storeAofDecisions(decisions, doinsert)
        if doinsert:
            db.commit()
        return decision_ids
    except Exception as exc:  # noqa: BLE001 - structured metadata must not cost the hand
        try:
            db.rollback()
        except Exception as rollback_exc:  # noqa: BLE001 - report the first fault
            print(f"[WARN] could not roll back the AoF decision transaction: {rollback_exc}")
        print(f"[WARN] structured AoF decisions not stored: {exc}")
        return []


def _generate_auto_notes(hand: Any, db: Any) -> list:
    """Read the hand into notes, or into none if the rule engine fails.

    What a hand is worth saying about it is not worth the hand itself. The
    rules read cards, boards and action shapes that vary by site and by game,
    so they are the part of this most likely to meet something unforeseen --
    and a live capture cannot come back for a hand it has already passed.
    A failure here costs the note and is logged; the hand is still stored.
    """
    from fpdb_3_legacy.AutoNotes import generate_for_hand

    try:
        return generate_for_hand(hand, config=getattr(db, "config", None))
    except Exception as exc:  # noqa: BLE001 - a note must not cost the hand
        print(f"[WARN] no automatic notes for hand #{getattr(hand, 'handid', '?')}: {exc}")
        return []


def _resolve_hand_class(hand_class_name: str) -> Any:
    if hand_class_name not in HAND_CLASS_IMPORTS:
        raise CaptureNotImportableError(f"unsupported Hand.py class '{hand_class_name}'")
    from fpdb_3_legacy.Hand import DrawHand, HoldemOmahaHand, StudHand

    return {
        "HoldemOmahaHand": HoldemOmahaHand,
        "DrawHand": DrawHand,
        "StudHand": StudHand,
    }[hand_class_name]


def _normalized_gametype(gametype: dict[str, Any]) -> dict[str, Any]:
    normalized = dict(gametype)
    normalized.setdefault("type", "ring")
    normalized.setdefault("limitType", "nl")
    normalized.setdefault("currency", "USD")
    normalized["sb"] = Decimal(str(normalized.get("sb", "0")))
    normalized["bb"] = Decimal(str(normalized.get("bb", "0")))
    normalized["ante"] = Decimal(str(normalized.get("ante", "0")))
    normalized.setdefault("mix", "none")
    normalized.setdefault("maxSeats", None)
    return normalized


def _parse_capture_start_time(timestamp: Any) -> datetime.datetime:
    if isinstance(timestamp, datetime.datetime):
        return timestamp.replace(tzinfo=None)
    if isinstance(timestamp, str) and timestamp:
        try:
            return datetime.datetime.fromisoformat(timestamp.replace("Z", "+00:00")).replace(tzinfo=None)
        except ValueError:
            pass
    return datetime.datetime(1970, 1, 1)
