"""Read the player records in one iPoker game."""

from __future__ import annotations

import re
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

from fpdb_3_legacy.HandHistoryConverter import FpdbParseError

_PLAYERS_BLOCK = re.compile(r"<players(?:\s[^<>]*)?>.*?</players\s*>", re.DOTALL)
_PLAYER_START = re.compile(r"""<player(?=[\s/>])(?:[^<>"']|"[^"]*"|'[^']*')*>""")
_ATTRIBUTE = re.compile(r"""\s+([\w:.-]+)\s*=\s*(?:"([^"]*)"|'([^']*)')""")


_CURRENCY = r"(?:â‚¬|\u00e2\u0082\u00ac|Â£|[€$£₹₽₴]|[A-Z]{3}|kr)"
_MONEY = re.compile(rf"\s*(?:{_CURRENCY}\s*)?([0-9][0-9.,\s'’]*)(?:\s*{_CURRENCY})?\s*")


def player_money(value: str, field: str, seat: int) -> str:
    """Normalize an iPoker amount without treating an invalid value as zero."""
    match = _MONEY.fullmatch(value)
    if not match:
        raise FpdbParseError(f"iPoker invalid {field} at seat {seat}")
    amount = re.sub(r"[\s'’]", "", match.group(1))
    parts = re.split(r"[.,]", amount)
    separators = re.findall(r"[.,]", amount)
    if not separators:
        return amount
    if len(parts[-1]) in (1, 2):
        groups, fraction = parts[:-1], parts[-1]
    else:
        groups, fraction = parts, None
    if not groups[0] or any(len(group) != 3 for group in groups[1:]) or any(not group for group in parts):
        raise FpdbParseError(f"iPoker invalid {field} at seat {seat}")
    whole = "".join(groups)
    return f"{whole}.{fraction}" if fraction is not None else whole


def _player_elements(text: str) -> list[tuple[Any, re.Match[str]]]:
    blocks = list(_PLAYERS_BLOCK.finditer(text))
    if not blocks:
        if "<players" in text:
            raise FpdbParseError("iPoker malformed players block")
        return []
    if len(blocks) != 1:
        raise FpdbParseError("iPoker expected one players block per hand")
    block = blocks[0].group()
    try:
        root = ElementTree.fromstring(block)
    except (ElementTree.ParseError, DefusedXmlException) as exc:
        raise FpdbParseError(f"iPoker malformed players XML: {exc}") from exc
    elements = root.findall("player")
    tags = list(_PLAYER_START.finditer(block))
    if len(tags) != len(elements):
        raise FpdbParseError("iPoker unexpected nested player record")
    return list(zip(elements, tags, strict=True))


def _empty_seat(attrs: dict[str, str], seat: int) -> bool:
    amounts = ("chips", "win", "bet", "rakeamount")
    return all(Decimal(player_money(attrs[key], key, seat)) == 0 for key in amounts if attrs.get(key, "").strip())


def _raw_player_name(tag: re.Match[str]) -> str:
    for attribute in _ATTRIBUTE.finditer(tag.group()):
        if attribute.group(1) == "name":
            return (attribute.group(2) if attribute.group(2) is not None else attribute.group(3)).strip()
    raise FpdbParseError("iPoker player missing name")


def iter_player_entries(text: str) -> Iterator[tuple[dict[str, str], list[dict[str, str]]]]:
    """Yield attributes of direct player children from this game's players block.

    Keep names in their XML spelling, as action and card regexes use that same
    spelling. Other attributes are decoded by the XML reader. The XML parser
    handles paired tags and nested knockout elements without reading their
    attributes as player attributes.
    """
    seats: set[int] = set()
    names: set[str] = set()
    records = []
    for element, tag in _player_elements(text):
        attrs = dict(element.attrib)
        seat = attrs.get("seat", "")
        name = attrs.get("name", "").strip()
        if not seat.isdigit() or "name" not in attrs:
            raise FpdbParseError("iPoker player missing valid seat or name")
        if int(seat) in seats:
            raise FpdbParseError(f"iPoker duplicate seat {seat}")
        seats.add(int(seat))
        if not name:
            # Empty seats may carry a dead button. Never invent a player.
            if not _empty_seat(attrs, int(seat)):
                raise FpdbParseError(f"iPoker unnamed occupied seat {seat}")
            continue
        if not attrs.get("chips", "").strip():
            raise FpdbParseError(f"iPoker player at seat {seat} missing chips")
        if name in names:
            raise FpdbParseError(f"iPoker duplicate player at seat {seat}")
        if attrs.get("dealer", "0") not in ("0", "1"):
            raise FpdbParseError(f"iPoker invalid dealer flag at seat {seat}")
        names.add(name)
        attrs["name"] = _raw_player_name(tag)
        records.append((attrs, [dict(child.attrib) for child in element.findall("knockout")]))
    yield from records


def iter_source_seats(text: str) -> Iterator[tuple[int, str, str | None]]:
    """Read occupied source rows before validation or tournament seat remapping."""
    for element, tag in _player_elements(text):
        attrs = element.attrib
        if not attrs.get("seat", "").isdigit() or not attrs.get("name", "").strip():
            continue
        seat = int(attrs["seat"])
        chips = player_money(attrs["chips"], "chips", seat) if attrs.get("chips", "").strip() else None
        yield seat, _raw_player_name(tag), chips


def iter_player_records(text: str) -> Iterator[dict[str, str]]:
    """Yield the attributes of each occupied player in one hand."""
    for attrs, _knockouts in iter_player_entries(text):
        yield attrs


def dead_button_seat(text: str) -> int | None:
    """Return a dealer seat with no occupant, without creating a player."""
    for element, _tag in _player_elements(text):
        attrs = element.attrib
        if not attrs.get("name", "").strip() and attrs.get("dealer") == "1":
            if not attrs.get("seat", "").isdigit() or not _empty_seat(attrs, int(attrs["seat"])):
                raise FpdbParseError("iPoker invalid dead button seat")
            return int(attrs["seat"])
    return None
