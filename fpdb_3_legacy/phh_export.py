"""Lossless PHH export for the Hand variants the PHH importer can represent."""

from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from datetime import time as datetime_time
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from fpdb_3_legacy.phh_import import GAMES, PHHDocument, PHHImportError, build_hand, iter_documents

UNSUPPORTED = "unsupported"
MALFORMED = "malformed"
_KEY = re.compile(r"^[A-Za-z0-9_-]+$")
_VARIANT_BY_GAME = {
    (mapping.category, mapping.limit_type): variant for variant, mapping in GAMES.items()
}
UNSUPPORTED_GAME_CATEGORIES = {
    "2_holdem": "PHH does not distinguish this two-board variant",
    "irish": "Irish Hold'em has a distinct four-card deal and discard rule",
    "fusion": "Fusion's staged hole-card deal is not represented by the PHH mapping",
    "5_omahahi": "PHH's Omaha mapping has exactly four hole cards",
    "6_omahahi": "PHH's Omaha mapping has exactly four hole cards",
    "5_omaha8": "PHH's Omaha Hi/Lo mapping has exactly four hole cards",
    "6_omaha8": "PHH's Omaha Hi/Lo mapping has exactly four hole cards",
    "5_studhi": "PHH maps seven-card stud, not five-card stud",
    "sstudhilo": "PHH has no Super Stud selection mapping",
    "fivedraw": "PHH has no five-card draw mapping",
    "a5_3draw": "PHH has no ace-to-five triple-draw mapping",
    "a5_1draw": "PHH has no ace-to-five single-draw mapping",
    "27_razz": "PHH has no seven-card lowball stud mapping",
    "badacey": "PHH has no Badacey mapping",
    "badeucey": "PHH has no Badeucey mapping",
    "drawmaha": "PHH has no Drawmaha mapping",
    "ari": "PHH has no Ari mapping",
    "drawmadugi": "PHH has no Dramadugi mapping",
    "drawmaha_high": "PHH has no Drawmaha mapping",
    "drawmaha_captain": "PHH has no Captain mapping",
}
_HOLE_CARD_COUNTS = {
    "FT": 2, "NT": 2, "NS": 2, "PO": 4, "FO/8": 4, "F7S": 7,
    "F7S/8": 7, "FR": 7, "N2L1D": 5, "F2L3D": 5, "FB": 4,
}


@dataclass(frozen=True)
class PHHExportCapability:
    variant: str | None
    supported: bool
    lossless: bool
    reason: str = ""
    minimum_version: int = 1


PHH_EXPORT_CAPABILITIES: Mapping[str, PHHExportCapability] = {
    variant: PHHExportCapability(variant, mapping.lossless, mapping.lossless)
    for variant, mapping in GAMES.items()
}


def phh_export_capability(game_or_hand: Any) -> PHHExportCapability:
    """Return the explicit PHH capability for a game mapping or fpdb Hand."""
    game = getattr(game_or_hand, "gametype", game_or_hand)
    if not isinstance(game, Mapping):
        return PHHExportCapability(None, False, False, "the object has no fpdb game mapping")
    category, limit_type = game.get("category"), game.get("limitType")
    variant = _VARIANT_BY_GAME.get((category, limit_type)) if isinstance(category, str) and isinstance(limit_type, str) else None
    if variant is None:
        reason = UNSUPPORTED_GAME_CATEGORIES.get(
            str(game.get("category")),
            f"PHH has no lossless mapping for {game.get('category')!r}/{game.get('limitType')!r}",
        )
        return PHHExportCapability(
            None,
            False,
            False,
            reason,
        )
    if hasattr(game_or_hand, "gametype"):
        restriction = _hand_capability_restriction(game_or_hand, game, variant)
        if not restriction and game.get("base") == "draw" and not isinstance(
            getattr(game_or_hand, "_phh_source_data", None), Mapping
        ):
            restriction = _draw_evidence_restriction(game_or_hand)
        if restriction:
            return PHHExportCapability(variant, False, False, restriction)
    return PHH_EXPORT_CAPABILITIES[variant]


def _hand_capability_restriction(hand: Any, game: Mapping[str, Any], variant: str) -> str | None:
    if game.get("type", "ring") != "ring":
        return "the PHH importer does not yet model tournament hands"
    if getattr(hand, "runItTimes", 0):
        return "run-it-twice boards are not losslessly represented yet"
    if getattr(hand, "rake", None) not in (None, Decimal(0)):
        return "PHH does not represent the rake amount separately"
    if getattr(hand, "bombPot", 0) or getattr(hand, "splashPot", 0):
        return "bomb-pot and splash-pot rules are not represented yet"
    expected_cards = _HOLE_CARD_COUNTS[variant]
    if game.get("base") == "hold":
        for street_cards in getattr(hand, "holecards", {}).values():
            for visible, down in street_cards.values():
                known = [card for card in (*visible, *down) if card not in {"0x", "??"}]
                if len(known) > expected_cards:
                    return f"the hand contains more than {expected_cards} private cards"
    # A PHH-imported hand re-emits its preserved source document verbatim, and that
    # document imported successfully, so it re-imports by construction: no betting
    # walk can find a truer refusal than the document itself. The walk reads stakes
    # from gametype, which the importer derives from the blinds, while the document's
    # own min_bet may differ (blinds [1, 2] with min_bet = 1) -- walking such a hand
    # would refuse documents that round-trip.
    preserved = getattr(hand, "_phh_source_data", None)
    return (
        None
        if isinstance(preserved, Mapping)
        else _stud_fixed_limit_levels_reason(game) or _unrepresentable_betting_reason(hand, game)
    )


def _unnamed_discard_from_known_hand(before: list[str], action: Any) -> bool:
    if not before or _UNKNOWN_CARDS.intersection(before):
        return False
    named = str(action[3]).split() if len(action) > 3 and action[3] else []
    return len(named) < action[2]


def _ambiguous_draw_replacements(before, kept, drawn, full_discard) -> bool:
    if full_discard or drawn or not _UNKNOWN_CARDS.intersection(before):
        return False
    return bool((set(kept) - _UNKNOWN_CARDS) - (set(before) - _UNKNOWN_CARDS))


def _unmatched_draw_evidence(hand: Any) -> bool:
    for (street, name) in getattr(hand, "drawReplacementEvidence", {}):
        if not any(action[0] == name and action[1] == "discards" for action in hand.actions.get(street, ())):
            return True
    return False


def _draw_action_restriction(hand, street, action, previous, evidence, consumed) -> str | None:
    from fpdb_3_legacy.draw_replacement_storage import recorded_replacements

    name, kind = action[:2]
    if kind not in {"discards", "stands pat"}:
        return None
    before = previous.get(name, [])
    if kind == "discards" and _unnamed_discard_from_known_hand(before, action):
        return "PHH cannot express an unnamed discard from a fully known holding"
    entry = hand.holecards.get(street, {}).get(name)
    if not entry:
        cards = evidence.get((street, name))
        if kind == "discards" and cards and len(cards) == action[2] and all(card == "0x" for card in cards):
            consumed.add((street, name))
        return None
    drawn, kept = entry
    before = before or ["0x"] * len(kept)
    if kind == "stands pat" and before and not _UNKNOWN_CARDS.intersection(before) and not (
        set(drawn + kept) - _UNKNOWN_CARDS
    ):
        return None
    full_discard = kind == "discards" and action[2] == len(before) == len(kept) and len(before) in (4, 5)
    recorded = recorded_replacements(hand, street, name, action[2]) if kind == "discards" else None
    if kind == "discards" and (street, name) in evidence and recorded is None:
        return "stored replacement evidence conflicts with the previous holding or discards"
    if recorded is not None:
        consumed.add((street, name))
    if kind == "discards" and recorded is None and _ambiguous_draw_replacements(before, kept, drawn, full_discard):
        return "drawn cards cannot be distinguished from previously unknown kept cards after storage"
    previous[name] = list(drawn) + list(kept)
    return None


def _draw_evidence_restriction(hand: Any) -> str | None:
    """Refuse to silently lose known cards when their draw provenance was not stored."""
    from fpdb_3_legacy.draw_replacement_storage import ReplacementLoadState

    if getattr(hand, "drawReplacementLoadState", None) == ReplacementLoadState.INVALID:
        return "stored draw replacement evidence is invalid"

    evidence = getattr(hand, "drawReplacementEvidence", {})
    consumed = set()

    if _unmatched_draw_evidence(hand):
        return "stored replacement evidence has no matching discard action"
    previous = {
        name: list(entry[0]) + list(entry[1])
        for name, entry in hand.holecards.get("DEAL", {}).items()
    }
    for street in ("DRAWONE", "DRAWTWO", "DRAWTHREE"):
        for action in hand.actions.get(street, []):
            reason = _draw_action_restriction(hand, street, action, previous, evidence, consumed)
            if reason:
                return reason
    if set(evidence) - consumed:
        return "stored replacement evidence has no matching discard action"
    return None


def _stud_fixed_limit_levels_reason(game: Mapping[str, Any]) -> str | None:
    """Refuse stud fixed-limit exports whose bet levels the hand cannot support (#1321).

    The exporter maps small_bet = gametype bb and big_bet = 2 * bb for every
    fixed-limit game. For stud that mapping is only honest when the parser read
    real stakes from the hand text: Bovada, Merge, iPoker and PokerTracker write
    the placeholder pair "1"/"2" into gametype sb/bb when the text carries no
    stakes line (#1311), and the export then declares levels that contradict the
    hand's own amounts (measured on the corpus: Bovada stud bets of 0.05/0.10
    against declared 2/4), which the importer refuses at re-import. Refuse here
    as unrepresentable instead of emitting the contradicting document.

    The placeholder is matched on its exact written form, so genuine
    decimal-formatted stakes ("1.00"/"2.00", e.g. the Fulltilt $2/$4 stud hands
    that round-trip today) are never caught. #1311 tracks removing the
    placeholder at the parser source; once parsers leave sb/bb unset, the
    missing-levels branch below takes over. Non-stud or non-fixed-limit games
    are not this guard's concern and return None.
    """
    if game.get("base") != "stud" or game.get("limitType") != "fl":
        return None
    bb = game.get("bb")
    if bb is None:
        return "stud fixed-limit bet levels are not derivable from the hand: gametype bb is missing"
    try:
        level = Decimal(str(bb))
    except InvalidOperation:
        return f"stud fixed-limit bet levels are not derivable from the hand: gametype bb {bb!r} is not a number"
    if level <= 0:
        return f"stud fixed-limit bet levels are not derivable from the hand: gametype bb is {bb!r}"
    if str(game.get("sb")) == "1" and str(bb) == "2":
        return (
            "stud fixed-limit bet levels are the parser placeholder 1/2, not stakes read from the hand"
            " (#1311); the declared levels contradict the hand's own amounts"
        )
    return None


def _unrepresentable_betting_reason(hand: Any, game: Mapping[str, Any]) -> str | None:  # noqa: C901, PLR0912, PLR0915  # pylint: disable=too-many-return-statements
    """The first betting action whose exported PHH form would read back a different hand.

    The exporter writes every check or call as a bare ``cc`` and every bet, raise or
    completion as ``cbr <total>``. The importer reads ``cc`` as matching the street's
    level, capped by the player's remaining stack, and rejects a ``cbr`` that does not
    exceed that level or, no/pot limit, raises by less than the minimum. A native action
    those forms cannot express -- calling a full big blind when the posted big blind is
    a short all-in, say -- would reimport as a different hand, so the export refuses it
    explicitly rather than emit a lossy document. The walk below mirrors the importer's
    betting state (level, raise size, chips behind) action for action; what it does not
    mirror (turn order, street closure, fixed-limit bet sizes, the pot-limit maximum)
    stays covered by the round-trip comparison instead.
    """
    seats = sorted(getattr(hand, "players", None) or [], key=lambda player: int(player[0]))
    if not seats:
        return None
    names = [str(player[1]) for player in seats]
    if len(set(names)) != len(names):
        return None
    stacks = {str(player[1]): _decimal(player[2]) for player in seats}
    base = game.get("base")
    streets: tuple[str, ...]
    amount: Decimal | None
    if base == "hold":
        streets = ("PREFLOP", "FLOP", "TURN", "RIVER")
    elif base == "stud":
        streets = ("THIRD", "FOURTH", "FIFTH", "SIXTH", "SEVENTH")
    elif base == "draw":
        streets = ("DEAL", "DRAWONE", "DRAWTWO", "DRAWTHREE")
    else:
        return None
    antes = {name: Decimal(0) for name in names}
    blinds = {name: Decimal(0) for name in names}
    for action in hand.actions.get("BLINDSANTES", []):
        if len(action) < 3 or str(action[0]) not in stacks:
            continue
        name, kind, amount = str(action[0]), str(action[1]).casefold(), _decimal(action[2])
        if kind == "ante":
            antes[name] += amount
        elif kind in {"small blind", "big blind", "straddle", "button blind"}:
            blinds[name] += amount
        elif kind == "secondsb":
            # Dead common money: the exporter carries it as a pooled ante, which
            # never enters the street's committed bets or level -- mirror that.
            antes[name] += amount
        elif kind == "both":
            # Posting both blinds to rejoin: the exporter splits the post into its
            # dead part (a pooled ante) and its live part (a blind), by the game's
            # big blind. The walk must read the same split or it would refuse hands
            # the export now carries faithfully.
            big = _decimal(game.get("bb") or amount)
            antes[name] += amount - min(amount, big)
            blinds[name] += min(amount, big)
    # The importer posts antes and blinds capped by what each player has behind, and
    # never credits an uncalled bet back: mirror both exactly.
    behind = {name: stacks[name] - min(antes[name], stacks[name]) for name in names}
    min_bet = _decimal(game.get("bb", 0)) if game.get("limitType") != "fl" else None
    folded: set[str] = set()
    for street_index, street in enumerate(streets):
        committed = {}
        for name in names:
            posted = min(blinds[name], behind[name]) if street_index == 0 and base != "stud" else Decimal(0)
            committed[name] = posted
            behind[name] -= posted
        level = max(committed.values())
        # The largest live blind is the first raise to beat preflop; every later street
        # and stud's bring-in street start with no raise size yet.
        raise_size = level if street_index == 0 and base != "stud" else Decimal(0)
        for action in hand.actions.get(street, []):
            if len(action) < 2:
                continue
            name, kind = str(action[0]), str(action[1]).casefold()
            if name not in committed or kind in {"stands pat", "discards"}:
                continue
            if name in folded:
                return f"{name} acts on {street.lower()} after folding but PHH refuses any later action"
            if behind[name] <= 0:
                return f"{name} acts on {street.lower()} with no chips behind but PHH refuses any action by an all-in player"
            if kind == "folds":
                folded.add(name)
                continue
            if kind == "bringin":
                if base != "stud" or street_index != 0 or level > 0:
                    return f"{name} posts a bring-in on {street.lower()} but PHH only accepts it opening third street"
                amount = min(_decimal(action[2]), behind[name]) if len(action) > 2 else Decimal(0)
                committed[name] += amount
                behind[name] -= amount
                level = max(level, committed[name])
                continue
            if kind in {"checks", "calls"}:
                expected = min(level - committed[name], behind[name])
                if expected < 0:
                    expected = Decimal(0)
                if kind == "checks" and expected > 0:
                    return (
                        f"{name} checks on {street.lower()} facing a bet of {level} but PHH reads a bare"
                        f" check-or-call as calling {expected}"
                    )
                amount = _decimal(action[2]) if kind == "calls" and len(action) > 2 else None
                if amount is not None and amount != expected:
                    return (
                        f"{name} calls {amount} on {street.lower()} but PHH reads a bare call as {expected}"
                        f" (the street level is {level})"
                    )
                committed[name] += expected
                behind[name] -= expected
                continue
            if kind in {"bets", "raises", "completes"}:
                amount = _decimal(action[3] if kind in {"raises", "completes"} and len(action) > 3 else action[2])
                total = amount if kind in {"raises", "completes"} else committed[name] + amount
                added = total - committed[name]
                if total <= level:
                    return (
                        f"{name} {kind} to {total} on {street.lower()} but PHH rejects a bet or raise"
                        f" that does not exceed the street level of {level}"
                    )
                if added > behind[name]:
                    return f"{name} {kind} {added} on {street.lower()} with only {behind[name]} behind"
                if min_bet is not None:
                    minimum = level + max(raise_size, min_bet)
                    if total < minimum and added != behind[name]:
                        return (
                            f"{name} {kind} to {total} on {street.lower()} but PHH requires a raise to at"
                            f" least {minimum} (the street level is {level})"
                        )
                raise_size = max(raise_size, total - level)
                committed[name] = total
                behind[name] -= added
                level = total
    return None


def _toml_key(key: str) -> str:
    return key if _KEY.fullmatch(key) else json.dumps(key, ensure_ascii=False)


def _toml_value(value: Any) -> str:
    if value is True:
        rendered = "true"
    elif value is False:
        rendered = "false"
    elif value is None:
        raise ValueError("TOML has no null value")
    elif isinstance(value, (int, float, Decimal)):
        rendered = format(value, "f") if isinstance(value, Decimal) else repr(value)
    elif isinstance(value, (date, datetime, datetime_time)):
        rendered = value.isoformat()
    elif isinstance(value, str):
        rendered = json.dumps(value, ensure_ascii=False)
    elif isinstance(value, (list, tuple)):
        rendered = "[" + ", ".join(_toml_value(item) for item in value) + "]"
    elif isinstance(value, Mapping):
        rendered = "{ " + ", ".join(f"{_toml_key(str(k))} = {_toml_value(v)}" for k, v in value.items()) + " }"
    else:
        raise ValueError(f"PHH cannot encode {type(value).__name__}")
    return rendered


def _render_document(data: Mapping[str, Any]) -> str:
    lines = []
    for key, value in data.items():
        if value is None:
            continue
        lines.append(f"{_toml_key(str(key))} = {_toml_value(value)}")
    return "\n".join(lines) + "\n"


def _decimal(value: Any) -> Decimal:
    return value if isinstance(value, Decimal) else Decimal(str(value))


def _check_blind_positions(
    hand: Any,
    names: list[str],
    blinds: dict[str, Decimal],
    blind_kinds: dict[str, list[str]],
) -> None:
    """Refuse a blind post PHH would read back as another kind of post.

    PHH derives a post's kind from its position in ``blinds_or_straddles``: the first entry is
    the small blind, the second the big blind, any later one a straddle -- heads-up excepted,
    where the arrays are reversed and p1 carries the big blind. A blind posted out of position,
    an entering player's big blind for instance, would be re-imported as a straddle and move
    the action order, so such a hand is refused rather than exported as a different hand.
    """
    count = len(names)
    if count == 2:
        implied = ["big blind", "small blind"]
    else:
        implied = ["small blind", "big blind"] + ["straddle"] * (count - 2)
        if blinds[names[0]] == 0 and blinds[names[1]] == 0 and blinds[names[-1]] > 0:
            implied[-1] = "button blind"
    for index, name in enumerate(names):
        posted = blind_kinds[name]
        if blinds[name] > 0 and posted and any(kind != implied[index] for kind in posted):
            raise PHHImportError(
                UNSUPPORTED,
                f"{name} posted {' and '.join(posted)} where PHH reads a {implied[index]}: "
                "a blind posted out of position would be re-imported as another post and move the action order",
                source=str(getattr(hand, "in_path", "")),
            )


def _hand_document(hand: Any) -> dict[str, Any]:  # noqa: C901, PLR0912, PLR0915
    # PHH requires coordinated player ordering, forced bets, stakes, and street fields.
    capability = phh_export_capability(hand)
    if not capability.supported or capability.variant is None:
        raise PHHImportError(UNSUPPORTED, capability.reason, source=str(getattr(hand, "in_path", "")))

    # A PHH-imported Hand carries its source fields so details that fpdb intentionally does not
    # model (for example annotations) survive a PHH -> fpdb -> PHH cycle.
    source = getattr(hand, "_phh_source_data", None)
    if isinstance(source, Mapping):
        document = dict(source)
        if "table" not in document and "event" not in document:
            document["table"] = hand.tablename
        return document

    game = hand.gametype
    seats = sorted(hand.players, key=lambda player: int(player[0]))
    if not seats:
        raise PHHImportError(MALFORMED, "the hand has no players", source=str(getattr(hand, "in_path", "")))
    names = [str(player[1]) for player in seats]
    if len(set(names)) != len(names):
        raise PHHImportError(MALFORMED, "player names are not unique", source=str(getattr(hand, "in_path", "")))

    # PHH defines the final seat as the button. Rotate button games without changing the order
    # of actions, so physical seat numbers are represented relative to the dealer.
    if game.get("base") != "stud" and getattr(hand, "buttonpos", 0):
        button_name = next((str(p[1]) for p in seats if int(p[0]) == hand.buttonpos), None)
        if button_name is None:
            raise PHHImportError(UNSUPPORTED, "button position is outside the seated players")
        button_index = names.index(button_name)
        seats = seats[button_index + 1 :] + seats[: button_index + 1]
        names = [str(player[1]) for player in seats]
    player_id = {name: f"p{index}" for index, name in enumerate(names, start=1)}

    antes = {name: Decimal(0) for name in names}
    blinds = {name: Decimal(0) for name in names}
    blind_kinds: dict[str, list[str]] = {name: [] for name in names}
    for action in hand.actions.get("BLINDSANTES", []):
        if len(action) < 3 or action[0] not in player_id:
            continue
        name, kind, amount = str(action[0]), str(action[1]).casefold(), _decimal(action[2])
        if kind == "ante":
            antes[name] += amount
        elif kind in {"small blind", "big blind", "straddle", "button blind"}:
            blinds[name] += amount
            blind_kinds[name].append(kind)
        elif kind == "secondsb":
            # A second small blind is booked natively as dead common money, nothing
            # committed. PHH carries dead money as a pooled ante, which the importer
            # books as common money too, so the post survives the round-trip whole.
            antes[name] += amount
        elif kind == "both":
            # Posting both blinds to rejoin: native books the small-blind part as dead
            # common money and the big-blind part as a live committed blind. PHH carries
            # the dead part as a pooled ante and the live part as a blind; the position
            # check below refuses the hand when that live blind sits out of position,
            # where PHH would read it back as a straddle and move the action order.
            big = _decimal(game.get("bb") or amount)
            antes[name] += amount - min(amount, big)
            blinds[name] += min(amount, big)
            blind_kinds[name].append("big blind")
        else:
            # Never drop posted money silently: a post kind this exporter does not know
            # how to represent refuses the hand instead of understating its pot.
            raise PHHImportError(
                UNSUPPORTED,
                f"{name} posted a {kind!r} blind PHH cannot represent",
                source=str(getattr(hand, "in_path", "")),
            )

    # In heads-up Hold'em, PHH stores the blind arrays in button/small-blind order and the
    # importer reverses them when assigning the big blind to p1.
    blind_values = [blinds[name] for name in names]
    ante_values = [antes[name] for name in names]
    if game.get("base") != "stud" and len(names) == 2:
        ante_values = list(reversed(ante_values))
        big = next((blinds[n] for n in names if blinds[n] == _decimal(game.get("bb", 0)) and blinds[n] > 0), Decimal(0))
        small = next((blinds[n] for n in names if n != next((x for x in names if blinds[x] == big), None)), Decimal(0))
        blind_values = [small, big]

    if game.get("base") != "stud":
        _check_blind_positions(hand, names, blinds, blind_kinds)

    data: dict[str, Any] = {
        "variant": capability.variant,
        "antes": ante_values,
        "starting_stacks": [_decimal(player[2]) for player in seats],
        "players": names,
        "table": hand.tablename,
        "actions": [],
        "winnings": [sum((_decimal(amount) for player, amount in hand.collected if player == name), Decimal(0)) for name in names],
    }
    if game.get("base") != "stud":
        data["blinds_or_straddles"] = blind_values
    if game.get("currency") and game["currency"] != "play":
        data["currency"] = game["currency"]

    limit_type = game["limitType"]
    bet_size = _decimal(game.get("bb", 0))
    if limit_type == "fl":
        data["small_bet"] = bet_size
        data["big_bet"] = 2 * bet_size
    else:
        data["min_bet"] = bet_size

    if game.get("base") == "stud":
        bringin = next(
            (_decimal(action[2]) for street in hand.actions.values() for action in street if len(action) > 2 and str(action[1]).casefold() == "bringin"),
            None,
        )
        if bringin is not None:
            data["bring_in"] = bringin

    data["actions"] = _hand_actions(hand, names, player_id, blinds)
    if getattr(hand, "startTime", None) is not None:
        data["year"] = hand.startTime.year
        data["month"] = hand.startTime.month
        data["day"] = hand.startTime.day
        data["time"] = hand.startTime.time()
    return data


def _discard_count(action: Any) -> int:
    count = action[2] if len(action) > 2 else None
    if not isinstance(count, (int, Decimal)) or isinstance(count, bool):
        raise PHHImportError(UNSUPPORTED, "a discard needs a valid card count")
    if isinstance(count, Decimal) and not count.is_finite():
        raise PHHImportError(UNSUPPORTED, "a discard needs a valid card count")
    if count != int(count) or not 1 <= int(count) <= 5:
        raise PHHImportError(UNSUPPORTED, "a discard needs a valid card count")
    return int(count)


def _discard_cards(action: Any, count: int) -> str:
    cards = "".join(str(action[3]).split()) if len(action) > 3 and action[3] else ""
    if len(cards) % 2 or len(cards) > 2 * count:
        raise PHHImportError(UNSUPPORTED, "discard cards exceed or conflict with the recorded count")
    return cards.replace("0x", "??") + "??" * (count - len(cards) // 2)


def _draw_actions(
    hand: Any,
    street: str,
    names: list[str],
    player_id: Mapping[str, str],
    previous_drawn: dict[str, list[str]],
    result: list[str],
) -> None:
    from fpdb_3_legacy.draw_replacement_storage import recorded_replacements

    # PHH orders draw/discard events alongside betting actions on the same street.
    counts: dict[str, int] = {}
    for action in hand.actions.get(street, []):
        name = str(action[0])
        if name not in player_id:
            continue
        kind = str(action[1]).casefold()
        if kind == "stands pat":
            counts[name] = 0
            result.append(f"{player_id[name]} sd")
        elif kind == "discards":
            count = _discard_count(action)
            counts[name] = count
            cards = _discard_cards(action, count)
            result.append(f"{player_id[name]} sd {cards}".rstrip())
    for name in names:
        draw_count = counts.get(name)
        if not draw_count:
            continue
        entry = hand.holecards.get(street, {}).get(name)
        recorded = recorded_replacements(hand, street, name, draw_count)
        drawn = recorded if recorded is not None else (
            _replacement_cards(entry, previous_drawn.get(name, []), draw_count) if entry else []
        )
        if len(drawn) > draw_count:
            raise PHHImportError(UNSUPPORTED, "replacement count exceeds the recorded discard")
        drawn += ["0x"] * (draw_count - len(drawn))
        if drawn:
            cards = "".join("??" if card in {"0x", "??"} else str(card) for card in drawn)
            result.append(f"d dh {player_id[name]} {cards}")
            if entry:
                previous_drawn[name] = list(entry[0]) + list(entry[1])
            else:
                previous_drawn[name] = ["0x"] * len(previous_drawn.get(name, []))


def _replacement_cards(entry: Any, previous: list[str], count: int) -> list[str]:
    drawn = list(entry[0])
    # When every card was discarded, the final holding consists entirely
    # of replacements, including any card that was drawn again.
    if not drawn and count in (4, 5) and len(entry[1]) == count and (len(previous) == count or count == 5):
        return list(entry[1])
    # A newly visible card may have been held in an unknown previous slot.
    # Only infer a replacement from a fully known previous holding.
    if not drawn and previous and not _UNKNOWN_CARDS.intersection(previous):
        remaining = list(previous)
        for card in entry[1]:
            if card in remaining:
                remaining.remove(card)
            else:
                drawn.append(card)
    return drawn


def _new_cards(cards: list[str], dealt: list[str]) -> list[str]:
    """The cards in *cards* that *dealt* does not already hold, as a multiset difference."""
    remaining = list(dealt)
    new = []
    for card in cards:
        if card in remaining:
            remaining.remove(card)
        else:
            new.append(card)
    return new


_STUD_STREETS = ("THIRD", "FOURTH", "FIFTH", "SIXTH", "SEVENTH")
_UNKNOWN_CARDS = {"0x", "??"}


def _stud_known_cards(hand: Any) -> dict[str, dict[str, list[str]]]:
    """Each player's known cards by street, as running sorted lists.

    Room parsers slot stud hole cards differently — per-street new cards with
    a cumulative closed slot, or a cumulative open bracket with an empty
    closed slot — so raw ``[open, closed]`` entries compare representation,
    not meaning. What both conventions agree on is which cards a player is
    known to hold by each street. Unknown cards carry no identity and are
    dropped, and a street appears only where new cards became known, so an
    all-unknown entry on one side and no entry on the other cannot diverge.
    The up/down split is not compared: the conventions disagree on it, and
    the cumulative bracket even files down cards in the open slot.
    """
    names = {str(name) for players in hand.holecards.values() for name in players}
    streets = [street for street in _STUD_STREETS if street in hand.holecards]
    streets += sorted(set(hand.holecards) - set(_STUD_STREETS))
    known: dict[str, dict[str, list[str]]] = {}
    # Sorted: the mapping's insertion order decides which player's difference
    # _first_difference reports first, and that report is recorded in corpus
    # baselines — it must not depend on the hash seed.
    for name in sorted(names):
        running: set[str] = set()
        for street in streets:
            entry = hand.holecards[street].get(name)
            before = set(running)
            if entry:
                running |= {
                    str(card) for card in (*entry[0], *entry[1]) if str(card) not in _UNKNOWN_CARDS
                }
            if running != before:
                known.setdefault(street, {})[name] = sorted(running)
    return known


def _stud_completion_rows(actions: Mapping[str, list[list[Any]]]) -> set[tuple[str, int]]:
    """The ``(street, row index)`` of third-street raises that are completions.

    The PHH importer records a raise on third street that faces only the
    bring-in as ``completes`` (:meth:`Hand.addComplete`); room parsers record
    the same event as ``raises``. The amounts already agree — only the kind
    label differs — so the label is canonicalized on both sides by mirroring
    the importer's rule: no completion yet, and the bet level still at most
    the bring-in. A re-raise over a completion keeps its ``raises`` label.
    """
    completions: set[tuple[str, int]] = set()
    rows = actions.get("THIRD", [])
    bring_in = next(
        (_money(row[2]) for row in rows if len(row) > 2 and str(row[1]).casefold() == "bringin"),
        None,
    )
    if not isinstance(bring_in, Decimal):
        return completions
    level = Decimal(0)
    completed = False
    for index, row in enumerate(rows):
        if len(row) < 2:
            continue
        kind = str(row[1]).casefold()
        if kind == "bringin":
            amount = _money(row[2]) if len(row) > 2 else None
            if isinstance(amount, Decimal):
                level = max(level, amount)
        elif kind in {"bets", "raises", "completes"}:
            total = _money(row[3]) if kind in {"raises", "completes"} and len(row) > 3 else _money(row[2])
            if kind == "raises" and not completed and level <= bring_in:
                completions.add(("THIRD", index))
                completed = True
            if isinstance(total, Decimal):
                level = max(level, total)
    return completions


def _hand_actions(hand: Any, names: list[str], player_id: Mapping[str, str], blinds: Mapping[str, Decimal]) -> list[str]:  # noqa: C901, PLR0912, PLR0915
    # The action state machine preserves PHH ordering across deal, draw, and betting events.
    game = hand.gametype
    base = game["base"]
    result: list[str] = []
    committed = {name: Decimal(0) for name in names}
    size_by_category = {"holdem": 2, "6_holdem": 2, "omahahi": 4, "omahahilo": 4,
                        "27_1draw": 5, "27_3draw": 5, "badugi": 4}
    # Stud hole cards reach the exporter under two conventions: the PHH adapter's
    # (each street's entry holds only that street's new cards, the closed slot
    # cumulative) and the cumulative-bracket one some room parsers produce (the
    # open slot holds every card known before the street, the closed slot empty).
    # Dealing the difference against what each player was already dealt serves
    # both, and dealing an unknown card keeps every player still in served, as
    # PHH requires before the street's betting opens.
    dealt: dict[str, list[str]] = {name: [] for name in names}
    folded_before: set[str] = set()

    def deal_stud(street: str, initial: bool) -> None:
        for name in names:
            if name in folded_before:
                continue
            entry = hand.holecards.get(street, {}).get(name)
            visible, down = entry if entry else ([], [])
            cards = _new_cards([*down, *visible], dealt[name])
            if initial:
                if len(cards) < 3:
                    # Third street deals two down cards then the up card. The
                    # unknown cards are down cards, padded ahead of the open
                    # slot, unless the open slot carries several cards: only
                    # the cumulative-bracket convention does that, with down
                    # cards in it, so the unknown card is the up card, last.
                    at = len(cards) if not down and len(visible) >= 2 else len(down)
                    cards = cards[:at] + ["0x"] * (3 - len(cards)) + cards[at:]
                cards = cards[:3]
            elif not cards:
                cards = ["0x"]
            text = "".join("??" if card in {"0x", "??"} else str(card) for card in cards)
            if text:
                result.append(f"d dh {player_id[name]} {text}")
                dealt[name] = dealt[name] + cards

    def deal_private(street: str) -> None:
        """The initial deal of a button or draw game, unknown cards padded in."""
        for name in names:
            entry = hand.holecards.get(street, {}).get(name)
            visible, down = entry if entry else ([], [])
            cards = list(down) + list(visible)
            required = size_by_category.get(game["category"], 0)
            if len(cards) < required:
                cards.extend(["0x"] * (required - len(cards)))
            cards = cards[:required]
            text = "".join("??" if card in {"0x", "??"} else str(card) for card in cards)
            if text:
                result.append(f"d dh {player_id[name]} {text}")

    streets: tuple[str, ...]
    if base == "hold":
        deal_private("PREFLOP")
        streets = ("PREFLOP", "FLOP", "TURN", "RIVER")
    elif base == "stud":
        streets = ("THIRD", "FOURTH", "FIFTH", "SIXTH", "SEVENTH")
    else:
        deal_private("DEAL")
        streets = ("DEAL", "DRAWONE", "DRAWTWO", "DRAWTHREE")
    previous_drawn = {
        name: list(hand.holecards.get("DEAL", {}).get(name, ([], []))[0])
        + list(hand.holecards.get("DEAL", {}).get(name, ([], []))[1])
        for name in names
    }

    for street in streets:
        committed = {name: (blinds.get(name, Decimal(0)) if street in {"PREFLOP", "DEAL"} else Decimal(0)) for name in names}
        if base == "stud":
            # A street only deals when it happened and the hand is still live:
            # once a fold leaves one player the hand is over, and PHH refuses
            # any further action, deals included.
            live = [name for name in names if name not in folded_before]
            if street == "THIRD" or (len(live) >= 2 and (hand.actions.get(street) or hand.holecards.get(street))):
                deal_stud(street, initial=street == "THIRD")
        if base == "hold":
            board = hand.board.get(street, [])
            if board:
                result.append("d db " + "".join(str(card) for card in board))
        if base == "draw" and street != "DEAL":
            _draw_actions(hand, street, names, player_id, previous_drawn, result)

        for action in hand.actions.get(street, []):
            if len(action) < 2:
                continue
            name, kind = str(action[0]), str(action[1]).casefold()
            if name not in player_id:
                continue
            who = player_id[name]
            if kind in {"stands pat", "discards"}:
                continue
            if kind == "folds":
                result.append(f"{who} f")
                folded_before.add(name)
            elif kind in {"checks", "calls"}:
                result.append(f"{who} cc")
                if kind == "calls" and len(action) > 2:
                    committed[name] += _decimal(action[2])
            elif kind in {"bets", "raises", "completes"}:
                amount = _decimal(action[3] if kind in {"raises", "completes"} and len(action) > 3 else action[2])
                total = amount if kind in {"raises", "completes"} else committed[name] + amount
                result.append(f"{who} cbr {_toml_value(total)}")
                committed[name] = total
            elif kind == "bringin":
                result.append(f"{who} pb")

    # Show/muck markers are showdown actions in PHH: only players still in the
    # hand when it ends take them, and only when the hand reached a showdown.
    # A folded player's known cards already ride in the deal above; emitting a
    # marker for them would be an action after their fold, which PHH refuses.
    folded = {
        str(action[0])
        for rows in hand.actions.values()
        for action in rows
        if len(action) > 1 and str(action[1]).casefold() == "folds"
    }
    alive = [name for name in names if name not in folded]
    if len(alive) >= 2:
        for name in alive:
            # A cardless PHH sm forfeits the pot. Native reloads can mark a
            # paid player as mucked when their cards were not shown.
            if name in getattr(hand, "mucked", set()) and not hand.collectees.get(name, 0):
                result.append(f"{player_id[name]} sm")
            elif name in getattr(hand, "shown", set()):
                result.append(f"{player_id[name]} sm -")
    return result


def export_hand_to_phh(hand: Any) -> str:
    """Export one supported fpdb Hand as PHH TOML, refusing lossy game mappings."""
    capability = phh_export_capability(hand)
    if not capability.supported:
        raise PHHImportError(UNSUPPORTED, capability.reason, source=str(getattr(hand, "in_path", "")))
    return _render_document(_hand_document(hand))


def canonical_hand_semantics(hand: Any) -> dict[str, Any]:
    """Return the stable semantic fields shared by a Hand and its PHH re-import."""
    players = sorted(hand.players, key=lambda player: int(player[0]))
    action_streets = {}
    for street in hand.actionStreets:
        rows = []
        for action in hand.actions.get(street, []):
            rows.append([str(value) if isinstance(value, Decimal) else value for value in action])
        if street == "BLINDSANTES":
            rows.sort(key=lambda action: (str(action[1]), str(action[0]), tuple(map(str, action[2:]))))
        action_streets[street] = rows
    return {
        "game": {key: hand.gametype.get(key) for key in ("type", "base", "category", "limitType", "currency")},
        "players": [[int(p[0]), str(p[1]), str(p[2])] for p in players],
        "button": hand.buttonpos,
        "table": hand.tablename,
        "start_time": hand.startTime.isoformat() if hand.startTime is not None else None,
        "tournament": {
            "number": hand.tourNo,
            "name": hand.tourneyName,
            "buyin": str(hand.buyin) if hand.buyin is not None else None,
            "fee": str(hand.fee) if hand.fee is not None else None,
            "level": hand.level,
        },
        "actions": action_streets,
        "holecards": hand.holecards,
        "discards": hand.discards,
        "board": hand.board,
        "collected": hand.collected,
        "collectees": {name: str(amount) for name, amount in hand.collectees.items()},
        "total_pot": str(hand.totalPot()),
        "total_collected": str(hand.totalcollected),
        "rake": str(hand.rake) if hand.rake is not None else None,
        "pot": {
            "committed": {name: str(amount) for name, amount in hand.pot.committed.items()},
            "returned": {name: str(amount) for name, amount in hand.pot.returned.items()},
            "side_pots": [
                {"amount": str(amount), "eligible": sorted(players)} for amount, players in hand.pot.pots
            ],
        },
        "shown": sorted(hand.shown),
        "mucked": sorted(hand.mucked),
    }


def _first_difference(a: Any, b: Any, path: str = "") -> dict[str, Any] | None:
    difference = None
    if isinstance(a, Mapping) and isinstance(b, Mapping):
        for key in dict.fromkeys((*a.keys(), *b.keys())):
            child = f"{path}.{key}" if path else str(key)
            if key not in a or key not in b:
                difference = {"field": child, "expected": a.get(key), "actual": b.get(key)}
                break
            difference = _first_difference(a[key], b[key], child)
            if difference:
                break
    elif isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        for index, (left_item, right_item) in enumerate(zip(a, b)):
            difference = _first_difference(left_item, right_item, f"{path}[{index}]")
            if difference:
                break
        if difference is None and len(a) != len(b):
            index = min(len(a), len(b))
            difference = {"field": f"{path}[{index}]", "expected": a[index:], "actual": b[index:]}
    elif a != b:
        difference = {"field": path, "expected": a, "actual": b}
    return difference


def _enrich_action_difference(left: Mapping[str, Any], difference: dict[str, Any]) -> None:
    """Add the street and player of an action difference, when its field points at one."""
    match = re.match(r"^actions\.([^[]+)\[(\d+)\]", difference["field"])
    if match:
        street, row_index = match.group(1), int(match.group(2))
        try:
            action = left["actions"][street][row_index]
            difference["street"] = street
            difference["player"] = action[0]
        except (IndexError, KeyError, TypeError):
            pass


def compare_hand_semantics(expected: Any, actual: Any) -> dict[str, Any] | None:
    """Return the first structured semantic difference, or None when hands match."""
    left = canonical_hand_semantics(expected)
    difference = _first_difference(left, canonical_hand_semantics(actual))
    if difference is not None:
        _enrich_action_difference(left, difference)
    return difference


def _money(value: Any) -> Any:
    """An amount compares numerically; anything that is not a number keeps its text."""
    if isinstance(value, (bool, Decimal)):
        return value
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return value


def _prune_empty(value: Any) -> Any:
    """Drop empty containers, so a street a parser merely names cannot diverge."""
    if isinstance(value, Mapping):
        pruned = {key: _prune_empty(item) for key, item in value.items()}
        return {key: item for key, item in pruned.items() if item not in ({}, [], ())}
    if isinstance(value, (list, tuple)):
        return [_prune_empty(item) for item in value]
    return value


def _canonical_blind_rows(hand: Any, rows: list[list[Any]]) -> list[list[Any]]:
    """Canonicalize BLINDSANTES action rows for the native round-trip comparison.

    Dead-money posts (#1232). Room parsers book a second small blind, or the dead
    part of a both-blinds post, under their own kind labels ('secondsb', 'both'),
    while the PHH adapter can only carry dead money as a pooled ante. Both sides
    are canonicalized to (player, class, amount) rows -- 'dead' against 'live' --
    with a 'both' post split by the same rule the exporter uses, so a real
    difference (another amount, another player, money moved between the classes)
    still diverges. The all-in flag of a forced post is dropped: once a post
    splits into two rows the two sides compute it at different granularities.
    """
    big = _money(hand.gametype.get("bb") or 0)
    canonical = []
    for row in rows:
        player, kind = row[0], str(row[1]).casefold()
        amount = row[2] if len(row) > 2 else Decimal(0)
        if kind in {"ante", "secondsb"}:
            canonical.append([player, "dead", amount])
        elif kind in {"small blind", "big blind", "straddle", "button blind"}:
            canonical.append([player, "live", amount])
        elif kind == "both":
            live = min(amount, big) if big else amount
            if amount - live > 0:
                canonical.append([player, "dead", amount - live])
            canonical.append([player, "live", live])
        else:
            canonical.append(row)
    canonical.sort(key=lambda row: (str(row[1]), str(row[0]), tuple(map(str, row[2:]))))
    return canonical


def _native_semantics(hand: Any) -> dict[str, Any]:
    """canonical_hand_semantics normalized for a native hand and its PHH re-import.

    PHH numbers seats from the button, carries no timezone and records one winning
    per player rather than a payment order: absolute seat numbers, the button
    position, the start time's tzinfo and the order of ``collected`` are
    representation, not meaning. Amounts compare numerically, so ``2`` and
    ``2.00`` are the same money, and zero amounts carry no information. The
    tournament fields are dropped too: the exporter refuses tournament hands, so
    both sides are ring hands, whose tournament metadata no room parser agrees on.
    Showdown markers are compared only between players still in the hand when it
    ends, and only when a showdown happened: rooms that reveal every card in
    their history mark folders as shown too, which PHH cannot carry. The derived
    pot structure (side pots, total) is left out: each side computes it through
    its own code path, and the money meaning rides in committed, returned and
    collected, which both sides build action by action.
    """
    semantics = canonical_hand_semantics(hand)
    semantics["players"] = sorted([str(player[1]), _money(player[2])] for player in hand.players)
    del semantics["button"]
    del semantics["tournament"]
    start = hand.startTime
    semantics["start_time"] = start.replace(tzinfo=None).isoformat() if start is not None else None
    semantics["actions"] = {
        street: [[row[0], row[1], *[_money(value) for value in row[2:]]] for row in rows]
        for street, rows in semantics["actions"].items()
    }
    if semantics["actions"].get("BLINDSANTES"):
        semantics["actions"]["BLINDSANTES"] = _canonical_blind_rows(hand, semantics["actions"]["BLINDSANTES"])
    semantics["collected"] = sorted(
        [str(player), _money(amount)] for player, amount in hand.collected if _money(amount) != 0
    )
    semantics["collectees"] = {
        str(name): _money(amount) for name, amount in hand.collectees.items() if _money(amount) != 0
    }
    for key in ("total_collected", "rake"):
        if semantics[key] is not None:
            semantics[key] = _money(semantics[key])
    del semantics["total_pot"]
    semantics["pot"] = {
        "committed": {
            str(name): _money(amount) for name, amount in hand.pot.committed.items() if _money(amount) != 0
        },
        "returned": {
            str(name): _money(amount) for name, amount in hand.pot.returned.items() if _money(amount) != 0
        },
    }
    for key in ("holecards", "board", "discards"):
        semantics[key] = _prune_empty(semantics[key])
    # An entry whose cards are all unknown carries no information; the PHH
    # adapter drops it, so drop it on both sides rather than diverge on it.
    holecards = {}
    for street, players in semantics["holecards"].items():
        kept = {
            name: cards
            for name, cards in players.items()
            if len(cards) >= 2 and any(card != "0x" for card in (*cards[0], *cards[1]))
        }
        if kept:
            holecards[street] = kept
    semantics["holecards"] = holecards
    if hand.gametype.get("base") == "stud":
        # Stud representation normalizations (#1220). Room parsers and the PHH
        # adapter disagree on representation, not meaning, in two places:
        # the kind label of a third-street completion ('raises' against the
        # importer's 'completes', amounts identical), and the slotting of hole
        # cards (per-street entries against cumulative brackets, unknown cards
        # recorded as '0x' against not recorded at all). Both sides are
        # canonicalized the same way, so a real difference still diverges:
        # different known cards, a different street where a card became known,
        # or a re-raise over a completion. What is no longer compared is the
        # up/down split of the known cards and the count of unknown ones.
        for street, index in _stud_completion_rows(semantics["actions"]):
            semantics["actions"][street][index][1] = "completes"
        semantics["holecards"] = _stud_known_cards(hand)
    folded = {
        str(action[0])
        for rows in hand.actions.values()
        for action in rows
        if len(action) > 1 and str(action[1]).casefold() == "folds"
    }
    alive = [str(player[1]) for player in hand.players if str(player[1]) not in folded]
    if len(alive) >= 2:
        semantics["shown"] = sorted(name for name in semantics["shown"] if name not in folded)
        # A native reload can mark an unshown winner as mucked. PHH's
        # cardless sm forfeits the pot, so leave a paid player's show status
        # unspecified rather than inventing a show or losing the award.
        semantics["mucked"] = sorted(
            name for name in semantics["mucked"] if name not in folded and name not in semantics["collectees"]
        )
    else:
        del semantics["shown"]
        del semantics["mucked"]
    return semantics


def compare_native_round_trip(original: Any, rebuilt: Any) -> dict[str, Any] | None:
    """First semantic difference between a native hand and its PHH re-import.

    Unlike :func:`compare_hand_semantics`, which compares two hands of the same
    origin, this compares a hand a room parser built with the hand the PHH adapter
    rebuilt from its export, so what PHH cannot carry (absolute seats, button
    position, timezone, payment order) is normalized away and amounts compare
    numerically. ``None`` when the two hands mean the same thing.
    """
    left = _native_semantics(original)
    difference = _first_difference(left, _native_semantics(rebuilt))
    if difference is not None:
        _enrich_action_difference(left, difference)
    return difference


def round_trip_phh(document: PHHDocument) -> tuple[Any, Any, dict[str, Any] | None]:
    """Build, export, and rebuild a PHH document, returning both Hands and first diff."""
    original = build_hand(document)
    exported = export_hand_to_phh(original)
    with tempfile.TemporaryDirectory(prefix="fpdb-phh-roundtrip-") as temp_dir:
        path = Path(temp_dir) / "roundtrip.phh"
        path.write_text(exported, encoding="utf-8")
        rebuilt_document = next(iter_documents(path))
    if isinstance(rebuilt_document, PHHImportError):
        raise rebuilt_document
    rebuilt = build_hand(rebuilt_document)
    return original, rebuilt, compare_hand_semantics(original, rebuilt)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Import one PHH hand with fpdb and export it as PHH")
    parser.add_argument("source", help="path to a single-hand .phh file")
    parser.add_argument("destination", help="output .phh path")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        parsed = list(iter_documents(args.source))
        errors = [item for item in parsed if isinstance(item, PHHImportError)]
        if errors:
            raise errors[0]
        documents = [item for item in parsed if isinstance(item, PHHDocument)]
        if len(documents) != 1:
            raise PHHImportError(MALFORMED, f"expected one PHH hand, found {len(documents)}", source=args.source)
        hand = build_hand(documents[0])
        payload = export_hand_to_phh(hand)
        destination = Path(args.destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(payload, encoding="utf-8")
    except (PHHImportError, OSError, ValueError) as error:
        print(f"phh-export: error: {error}", file=sys.stderr)
        return 2
    print(f"Exported one hand to {destination}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
