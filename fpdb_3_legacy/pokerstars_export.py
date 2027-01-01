"""Export supported hands to PokerStars text with a checked round trip.

The generated text is a conversion. Keep its provenance manifest with it.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
from decimal import Decimal
from io import StringIO
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from fpdb_3_legacy.Hand import canonical_datetime_utc
from fpdb_3_legacy.parse_logging import private_parse_logging
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars


class ExportError(ValueError):
    """The input cannot be represented faithfully in the supported text subset."""


_CATEGORIES = {"holdem", "omahahi", "omahahilo", "5_omahahi", "5_omaha8", "6_omahahi"}
_BOARD_STREETS = ("FLOP", "TURN", "RIVER")


def _boards(hand):
    """Compare shared cards and numbered runs independently of parser layout."""
    split_at = next((i for i, street in enumerate(_BOARD_STREETS) if hand.board.get(street + "2")), 3)
    runs = []
    for run in range(1, 3 if split_at < 3 else 2):
        runs.append(tuple(
            tuple(hand.board.get(street + str(run)) or (hand.board.get(street) if run == 1 or i < split_at else ()) or ())
            for i, street in enumerate(_BOARD_STREETS)
        ))
    return tuple(runs)


def _actions(hand):
    result: dict[str, list[tuple]] = {}
    for street, actions in hand.actions.items():
        if not actions:
            continue
        key = street[:-1] if street in {s + "1" for s in _BOARD_STREETS} else street
        result.setdefault(key, []).extend((a[0], a[1], *(_action_value(v) for v in a[2:])) for a in actions)
    return result


def _tournament_facts(hand):
    if hand.gametype.get("type") != "tour":
        return None
    # PokerStars marks an omitted buy-in as NA with zero amounts.
    buyin = (None, None, None) if hand.buyinCurrency in (None, "NA") and not hand.buyin else (
        hand.buyin, hand.fee, hand.buyinCurrency,
    )
    return (str(hand.tourNo), *buyin, bool(hand.isKO), hand.koBounty, str(hand.level) if hand.level is not None else None)


def _action_value(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, (str, int, float, Decimal)):
        try:
            return Decimal(str(value))
        except ArithmeticError:
            return value
    return value


def _facts(hand):
    """Compare hand facts, ignoring display formatting."""
    game = hand.gametype
    holes = {
        player: sorted(card for group in groups for card in group if card != "0x")
        for player, groups in hand.holecards.get("PREFLOP", {}).items()
        if any(card != "0x" for group in groups for card in group)
    }
    return {
        "id": str(hand.handid),
        "time": canonical_datetime_utc(hand.startTime),
        "table": hand.tablename,
        "button": hand.buttonpos,
        "game": tuple(game.get(key) for key in ("type", "base", "category", "limitType", "currency", "fast")),
        "stakes": tuple(Decimal(str(game[key])) for key in ("sb", "bb")),
        "players": sorted((p[0], p[1], Decimal(str(p[2]))) for p in hand.players),
        "board": _boards(hand),
        "actions": _actions(hand),
        "holes": holes,
        "shown": set(hand.shown),
        "collected": {p: Decimal(str(v)) for p, v in hand.collectees.items() if Decimal(str(v)) != 0},
        "cash_out": dict(hand.cashOutAmounts),
        "cash_out_fees": dict(hand.cashOutFees),
        "returned": {p: Decimal(str(v)) for p, v in hand.pot.returned.items() if v},
        "pot": Decimal(str(hand.totalpot)),
        "rake": Decimal(str(hand.rake)),
        "tournament": _tournament_facts(hand),
    }


def _supported_tournament(hand) -> bool:
    # The text writer cannot reproduce awarded bounties or tournament results.
    if any(getattr(hand, key, None) for key in (
        "koCounts", "koWinnings", "tourneyRanks", "tourneyWinnings", "tourneyWinningsCurrency",
    )):
        return False
    token = str(hand.tourNo)
    if not token.isascii() or not token.isdecimal() or token.startswith("0") or len(token) > 19 or int(token) > 2**63 - 1:
        return False
    if hand.isProgressive or hand.mixed:
        return False
    if bool(hand.isKO) != bool(hand.koBounty) or (hand.koBounty and (
        hand.buyin is None or hand.koBounty < 0 or hand.koBounty > hand.buyin
    )):
        return False
    free = hand.buyinCurrency == "FREE" and hand.buyin == 0 and hand.fee == 0
    unknown = hand.buyinCurrency in (None, "NA") and not hand.buyin and not hand.fee
    return free or unknown or (hand.buyinCurrency in {"USD", "EUR", "GBP"}
                               and hand.fee is not None and hand.buyin is not None)


def _supported_hand(hand) -> bool:
    game = hand.gametype
    if game.get("type") not in {"ring", "tour"} or game.get("base") != "hold":
        return False
    currencies = {"T$"} if game.get("type") == "tour" else {"USD", "EUR", "GBP"}
    if game.get("category") not in _CATEGORIES or game.get("currency") not in currencies:
        return False
    if game.get("type") == "tour" and not _supported_tournament(hand):
        return False
    if game.get("limitType") not in {"nl", "pl", "fl"}:
        return False
    allowed = set(_BOARD_STREETS) | {s + str(run) for s in _BOARD_STREETS for run in (1, 2)}
    if any(cards for street, cards in hand.board.items() if street not in allowed):
        return False
    # The writer can represent shared betting and two runs. Independent
    # betting on the second board needs a different text representation.
    if any(hand.actions.get(street + "2") for street in _BOARD_STREETS):
        return False
    if not str(hand.handid).isascii() or not str(hand.handid).isdecimal():
        return False
    return (all(game.get(key) is not None for key in ("sb", "bb"))
            and isinstance(hand.startTime, datetime.datetime) and bool(hand.players)
            and all(len(p) >= 3 and p[2] is not None for p in hand.players))


def _tournament_header(hand, header: str) -> str:
    """Render monetary buy-ins from FPDB cents, preserving unknown values."""
    buyin_text = ""
    if hand.buyinCurrency == "FREE":
        buyin_text = "Freeroll "
    elif hand.buyinCurrency in {"USD", "EUR", "GBP"}:
        symbol = {"USD": "$", "EUR": "€", "GBP": "£"}[hand.buyinCurrency]
        bounty = Decimal(str(hand.koBounty or 0))
        amount = (Decimal(str(hand.buyin)) - bounty) / 100
        fee = Decimal(str(hand.fee)) / 100
        parts = [amount]
        if bounty:
            parts.append(bounty / 100)
        parts.append(fee)
        buyin_text = "+".join(f"{symbol}{part:f}" for part in parts) + " "
    prefix = f"Tournament #{hand.tourNo}, "
    # The generic hand writer uses internal cents for the buy-in segment.
    game = hand.getGameTypeAsString()
    return header.split(prefix, 1)[0] + prefix + buyin_text + game + hand._level_stakes_game_line_segment()


def _check_contributions(hand) -> None:
    if hand.gametype.get("type") == "tour":
        # Tournament parsing may auto-balance totalpot to the awards. Check
        # the independent contribution ledger before trusting that total.
        contributed = (sum(hand.pot.committed.values(), Decimal(0))
                       + sum(hand.pot.common.values(), Decimal(0)) + hand.pot.stp)
        if contributed != hand.totalpot:
            raise ExportError("Tournament contributions do not match the collected pot")


def export_hand(hand, config) -> str:
    """Render one hand, refusing output if reparsing changes its facts."""
    game = hand.gametype
    if not _supported_hand(hand):
        raise ExportError("Only complete supported hold'em and Omaha hands with numeric IDs are supported")
    _check_contributions(hand)
    if any("\n" in str(p[1]) or "\r" in str(p[1]) for p in hand.players):
        raise ExportError("Invalid player name")
    with private_parse_logging():
        output = StringIO()
        try:
            hand.writeHand(output)
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise ExportError("The hand cannot be rendered as PokerStars text") from exc
        lines = output.getvalue().splitlines()
        if len(lines) < 3 or " - " not in lines[0]:
            raise ExportError("Could not render a PokerStars header")
        # FPDB stores timestamps in UTC. PokerStars text labels this time ET.
        stamp = hand.startTime
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=datetime.UTC)
        eastern = stamp.astimezone(ZoneInfo("America/New_York"))
        header = lines[0].rsplit(" - ", 1)[0]
        if game.get("type") == "tour":
            header = _tournament_header(hand, header)
        lines[0] = header + " - " + eastern.strftime("%Y/%m/%d %H:%M:%S ET")
        if game.get("fast"):
            lines[0] = lines[0].replace("PokerStars Game #", "PokerStars Zoom Hand #", 1)
        text = "\n".join(lines) + "\n"
        try:
            parsed = PokerStars(config, in_path="export.txt", autostart=False).processHand(text)
            expected, actual = _facts(hand), _facts(parsed)
        except Exception as exc:
            raise ExportError("Generated PokerStars text could not be validated") from exc
        changed = [key for key, value in expected.items() if value != actual[key]]
        if changed:
            raise ExportError("PokerStars round trip changed fields: " + ", ".join(changed))
    return text


def _read_hands(source: Path, config, site: str | None):
    from fpdb_3_legacy.parser_debug import _build_converter, detect

    with private_parse_logging():
        detection, fobj, _ = detect(str(source), config, site)
        if fobj is None or fobj.ftype != "hh":
            raise ExportError(detection.message or "Input is not a recognised hand history")
        converter = _build_converter(fobj, config)
        try:
            converter.start()
        except Exception as exc:
            raise ExportError("The source history could not be parsed completely") from exc
        hands = converter.getProcessedHands()
        if not hands or converter.numErrors or converter.numPartial or converter.numSkipped or converter.numHands != len(hands):
            raise ExportError("Input contains unparsed or incomplete hands")
        if converter.whole_file[converter.index:].strip("﻿\x00 \t\r\n\f\v"):
            raise ExportError("Input contains an unconsumed hand fragment")
        if len({str(hand.handid) for hand in hands}) != len(hands):
            raise ExportError("Duplicate output hand IDs cannot be represented safely")
    return detection, hands


def export_file(source: Path, destination: Path, config, site: str | None = None) -> dict:
    """Export a whole file and a provenance sidecar, creating new files only.

    The legacy source_room field is a parser detection hint. Consult each
    hand's source_provenance for the actual evidence and certainty.
    """
    source, destination = Path(source), Path(destination)
    manifest_path = destination.with_name(destination.name + ".provenance.json")
    if destination.exists() or manifest_path.exists():
        raise ExportError("Output or provenance file already exists")
    with private_parse_logging():
        detection, hands = _read_hands(source, config, site)
        texts = [export_hand(hand, config) for hand in hands]
    payload = "\n".join(texts).encode("utf-8")
    manifest: dict[str, Any] = {
        "version": 1,
        "kind": "converted",
        "text_format": "PokerStars",
        "source_room": detection.site,
        "source_room_basis": "parser_detection",
        "source_room_declared": isinstance(detection.site, str) and all(
            (decision := getattr(hand, "source_provenance", None)) is not None
            and decision.resolved and decision.room is not None
            and decision.room.casefold() == detection.site.casefold()
            for hand in hands
        ),
        "source_converter": detection.converter,
        "sha256": hashlib.sha256(payload).hexdigest(),
        "hands": [{"output_hand_id": str(h.handid), "source_fpdb_hand_id": str(h.handid)} for h in hands],
    }
    if detection.converter == "Phenom":
        from fpdb_3_legacy.phenom_hand_id import phenom_hand_id_from_legacy

        for item in manifest["hands"]:
            item["source_hand_id"] = phenom_hand_id_from_legacy(item["source_fpdb_hand_id"])
    for item, hand in zip(manifest["hands"], hands):
        decision = getattr(hand, "source_provenance", None)
        item["source_provenance"] = decision.to_record() if decision is not None else None
        if hand.tourneyName:
            item["source_tournament_name"] = hand.tourneyName
    _write_export(destination, manifest_path, payload, manifest)
    return manifest


def _write_export(destination: Path, manifest_path: Path, payload: bytes, manifest: dict) -> None:
    # Exclusive creation prevents overwriting an existing history or manifest.
    created = []
    try:
        for path, data in ((destination, payload), (manifest_path, (json.dumps(manifest, indent=2) + "\n").encode())):
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            created.append(path)
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
    except OSError:
        for path in created:
            path.unlink(missing_ok=True)
        raise
