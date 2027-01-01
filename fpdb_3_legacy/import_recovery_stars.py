"""PokerStars NLHE adapter for local recovery previews."""

import re
from decimal import Decimal

from fpdb_3_legacy.import_recovery_preview import HandState, ParsedRecovery

_HEADER = re.compile(r"^PokerStars (?:Hand|Game) #", re.MULTILINE)
_ANY_HEADER = re.compile(r"^[^\r\n]{1,80} (?:Hand|Game) #", re.MULTILINE)


def _value(value):
    if isinstance(value, Decimal):
        return ("decimal", format(value, "f"))
    if isinstance(value, (tuple, list)):
        return tuple(_value(item) for item in value)
    if isinstance(value, dict):
        return tuple(sorted((key, _value(item)) for key, item in value.items()))
    return value


def _state(hand, namespace):
    seats = tuple((int(seat), name, _value(stack)) for seat, name, stack, *_ in hand.players)
    hero_seats = [seat for seat, name, _ in seats if name == hand.hero]
    if len(hero_seats) != 1 or hand.rake is None or not getattr(hand, "rake_parsed", False):
        return None
    actions = tuple((street, _value(hand.actions.get(street, ()))) for street in hand.allStreets)
    return HandState(namespace, str(hand.handid), hero_seats[0], hand.source_provenance.room,
                     str(hand.tourNo) if hand.tourNo is not None else None, seats, actions,
                     _value(hand.pot.returned), _value(hand.collectees), str(hand.rake),
                     str(hand.gametype["currency"]), True)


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
            text = data.decode(encoding, errors="strict")
            if len(_HEADER.findall(text)) != 1 or len(_ANY_HEADER.findall(text)) != 1:
                return ParsedRecovery("unsupported")
            parser = PokerStars(config, in_path="private.txt", autostart=False,
                                error_handler=ScopedParseErrorHandler(), source_declaration=declaration)
            hand = parser.processHand(text)
        except (FpdbError, UnicodeError, ValueError):
            return ParsedRecovery("rejected")
        provenance = hand.source_provenance
        if (not provenance or not provenance.resolved or provenance.id_namespace != declaration.id_namespace
                or (hand.gametype.get("base"), hand.gametype.get("category"), hand.gametype.get("limitType"))
                != ("hold", "holdem", "nl")):
            return ParsedRecovery("unsupported")
        state = _state(hand, declaration.id_namespace)
        return ParsedRecovery("accepted", state) if state else ParsedRecovery("unsupported")

    return parse
