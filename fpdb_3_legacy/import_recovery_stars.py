"""PokerStars NLHE adapter for local recovery previews."""

import re
from decimal import Decimal, DecimalException

from fpdb_3_legacy.import_recovery_preview import HandState, ParsedRecovery

_HEADER = re.compile(r"^PokerStars (?:Hand|Game) #", re.MULTILINE)
_ANY_HEADER = re.compile(r"^[^\r\n]{1,80} (?:Hand|Game) #", re.MULTILINE)
_STACKS = re.compile(r"^Seat \d+: .+ \((.*?) in chips\)\s*$", re.MULTILINE)
_SEATS = re.compile(r"^Seat \d+:", re.MULTILINE)
_AMOUNT = re.compile(r"[$€£]?(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?\Z")


def _money(value):
    """Preserve numeric value while removing insignificant decimal zeroes."""
    number = Decimal(str(value))
    if not number.is_finite():
        raise ValueError("Non-finite monetary value")
    if not number:
        return "0"
    text = format(number, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _value(value):
    if isinstance(value, Decimal):
        return ("decimal", _money(value))
    if isinstance(value, (tuple, list)):
        return tuple(_value(item) for item in value)
    if isinstance(value, dict):
        return tuple(sorted((key, _value(item)) for key, item in value.items()))
    return value


def state_from_hand(hand, namespace, *, stored=False):
    seats = tuple((int(seat), name, _money(stack)) for seat, name, stack, *_ in hand.players)
    hero_seats = [seat for seat, name, _ in seats if name == hand.hero]
    if len(hero_seats) != 1 or hand.rake is None or (not stored and not getattr(hand, "rake_parsed", False)):
        return None
    actions = tuple((street, _value(hand.actions.get(street, ()))) for street in hand.allStreets)
    board = tuple((street, tuple(sorted(hand.board.get(street, ())))) for street in ("FLOP", "TURN", "RIVER"))
    return HandState(namespace, str(hand.handid), hero_seats[0], hand.source_provenance.room,
                     str(hand.tourNo) if hand.tourNo is not None else None, seats, actions,
                     _value(hand.pot.returned), _value(hand.collectees), _money(hand.rake),
                     str(hand.gametype["currency"]), True, board)


def _settled(hand):
    """Require independently reconciled contributions and awards for a complete hand."""
    if not getattr(hand, "rake_parsed", False) or hand.rake is None or hand.totalpot is None:
        return False
    contributions = (sum(hand.pot.committed.values(), Decimal(0))
                     + sum(hand.pot.common.values(), Decimal(0)) + hand.pot.stp)
    return (hand.totalpot > 0 and hand.rake >= 0 and bool(hand.collectees)
            and contributions == hand.totalpot
            and sum(hand.collectees.values(), Decimal(0)) + hand.rake == hand.totalpot)


def stars_recovery_parser(config, declaration):
    """Build an adapter using an independently verified native declaration.

    The caller must establish the declaration's provenance outside this adapter.
    No database connection is used. Only complete single-hand NLHE is supported.
    """
    from fpdb_3_legacy.Exceptions import FpdbError
    from fpdb_3_legacy.hand_provenance import SourceKind
    from fpdb_3_legacy.ImprovedErrorHandler import ScopedParseErrorHandler
    from fpdb_3_legacy.PokerStarsToFpdb import PokerStars

    def parse(data, encoding):
        if declaration is None or declaration.kind != SourceKind.NATIVE or not declaration.id_namespace:
            return ParsedRecovery("unsupported")
        try:
            text = data.decode(encoding, errors="strict").removeprefix("\ufeff")
            if len(_HEADER.findall(text)) != 1 or len(_ANY_HEADER.findall(text)) != 1:
                return ParsedRecovery("unsupported")
            stacks = _STACKS.findall(text)
            opening = text.split("*** HOLE CARDS ***", 1)[0]
            if not stacks or len(stacks) != len(_SEATS.findall(opening)) or not all(
                _AMOUNT.fullmatch(stack) for stack in stacks
            ):
                return ParsedRecovery("rejected")
            parser = PokerStars(config, in_path="private.txt", autostart=False,
                                error_handler=ScopedParseErrorHandler(), source_declaration=declaration)
            hand = parser.processHand(text)
        except (FpdbError, UnicodeError, ValueError, DecimalException):
            return ParsedRecovery("rejected")
        provenance = hand.source_provenance
        if (not provenance or not provenance.resolved or provenance.id_namespace != declaration.id_namespace
                or (hand.gametype.get("base"), hand.gametype.get("category"), hand.gametype.get("limitType"))
                != ("hold", "holdem", "nl")):
            return ParsedRecovery("unsupported")
        if not _settled(hand):
            return ParsedRecovery("rejected")
        state = state_from_hand(hand, declaration.id_namespace)
        return ParsedRecovery("accepted", state) if state else ParsedRecovery("unsupported")

    return parse
