"""Export supported cash hands to PokerStars text with a checked round trip.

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


_CATEGORIES = {"holdem", "omahahi", "omahahilo", "5_omahahi", "5_omaha8"}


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
    """Compare the fields needed to reproduce a cash hand, ignoring display formatting."""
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
        "board": {street: list(cards) for street, cards in hand.board.items() if cards},
        "actions": {
            street: [(a[0], a[1], *(_action_value(v) for v in a[2:])) for a in actions]
            for street, actions in hand.actions.items() if actions
        },
        "holes": holes,
        "shown": set(hand.shown),
        "collected": {p: Decimal(str(v)) for p, v in hand.collectees.items()},
        "returned": {p: Decimal(str(v)) for p, v in hand.pot.returned.items() if v},
        "pot": Decimal(str(hand.totalpot)),
        "rake": Decimal(str(hand.rake)),
    }


def _supported_hand(hand) -> bool:
    game = hand.gametype
    if game.get("type") != "ring" or game.get("base") != "hold":
        return False
    if game.get("category") not in _CATEGORIES or game.get("currency") not in {"USD", "EUR", "GBP"}:
        return False
    if game.get("limitType") not in {"nl", "pl", "fl"}:
        return False
    if any(hand.board.get(s) for s in hand.board if s not in {"FLOP", "TURN", "RIVER"}):
        return False
    if not str(hand.handid).isascii() or not str(hand.handid).isdecimal():
        return False
    return (isinstance(hand.startTime, datetime.datetime) and bool(hand.players)
            and all(len(p) >= 3 and p[2] is not None for p in hand.players))


def export_hand(hand, config) -> str:
    """Render one cash hand, refusing output if reparsing changes its facts."""
    game = hand.gametype
    if not _supported_hand(hand):
        raise ExportError("Only complete USD, EUR or GBP cash hold'em and Omaha hands with numeric IDs are supported")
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
        lines[0] = lines[0].rsplit(" - ", 1)[0] + " - " + eastern.strftime("%Y/%m/%d %H:%M:%S ET")
        if game.get("fast"):
            lines[0] = lines[0].replace("PokerStars Game #", "PokerStars Zoom Hand #", 1)
        # The legacy writer logs seats instead of writing them.
        lines[2:2] = [f"Seat {p[0]}: {p[1]} ({hand.sym}{p[2]} in chips)" for p in hand.players]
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
    """Export a whole file and a provenance sidecar, creating new files only."""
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
        "source_converter": detection.converter,
        "sha256": hashlib.sha256(payload).hexdigest(),
        "hands": [{"output_hand_id": str(h.handid), "source_fpdb_hand_id": str(h.handid)} for h in hands],
    }
    if detection.converter == "Phenom":
        from fpdb_3_legacy.phenom_hand_id import phenom_hand_id_from_legacy

        for item in manifest["hands"]:
            item["source_hand_id"] = phenom_hand_id_from_legacy(item["source_fpdb_hand_id"])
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
