"""What each player did at a Draw exchange, as the replayer shows it (#1617).

A Draw round opens with an exchange: each live player stands pat or replaces
cards, then a betting round follows. The replayer already gives every recorded
exchange its own replay step (and its own ``HandsActions`` number); this module
states what that step *means*, without Qt and without a second poker engine:

* every exchange is anchored by hand, round, actor, seat and source action;
* an explicit ``stands pat`` is a PAT, a recorded count of zero is only a
  recorded zero (some rooms log ``DRAW 0`` without saying the player stood
  pat), an unreadable count stays unknown, and a live player with no exchange
  in a round that was played is reported as *unrecorded* -- never as a PAT;
* the cards discarded, kept and drawn are read from the replay states, which
  already apply the replayer's visibility rules: only what the frame of the
  exchange shows can appear, so a later showdown cannot leak into an exchange.

An exchange is a replay step, never a wagering opportunity: nothing here
creates a decision, and the betting sequence is left as the hand records it.

Only the formats listed in :data:`SUPPORTED_DRAW_FORMATS` are modelled. Other
Draw formats keep the plain replay and report why through
:func:`exchange_support`, so no global capability switch can claim more than
was implemented.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from fpdb_3_legacy.draw_exchange import DrawExchangeKey, reconstruct_exchange

#: The exchange rounds of a Draw hand, numbered as the room numbers them.
DRAW_ROUNDS: Mapping[str, int] = {"DRAWONE": 1, "DRAWTWO": 2, "DRAWTHREE": 3}

#: Draw formats whose exchanges are modelled: category -> (hand size, rounds).
#: A-5 Triple Draw was the first slice of #1617; 2-7 Triple Draw, 2-7 Single
#: Draw and Badugi the second. Any other Draw format (5 Card Draw, A-5 Single
#: Draw, Badacey, Badeucey, Drawmaha...) is reported as unsupported.
SUPPORTED_DRAW_FORMATS: Mapping[str, tuple[int, int]] = {
    "a5_3draw": (5, 3),
    "27_3draw": (5, 3),
    "27_1draw": (5, 1),
    "badugi": (4, 3),
}

#: The player replaced ``count`` cards (``count`` > 0).
STATUS_DRAW = "draw"
#: The source says the player stood pat.
STATUS_PAT = "pat"
#: The source records a draw of zero cards without saying "stands pat".
STATUS_RECORDED_ZERO = "recorded_zero"
#: The source records a draw whose count cannot be read.
STATUS_UNKNOWN = "unknown"
#: The player was live for a round that was played, and no exchange is recorded.
STATUS_UNRECORDED = "unrecorded"

#: Why a hand gets no exchange model.
UNSUPPORTED_NOT_DRAW = "not_draw"
#: A draw recorded in a round the format does not have: the source is not trusted.
UNSUPPORTED_ROUND_LIMIT = "round_limit_exceeded"


def _real(card: Any) -> bool:
    return isinstance(card, str) and len(card) == 2 and card not in {"0x", "00"}


def _known_hand(cards: Iterable[Any] | None, size: int) -> tuple[str, ...] | None:
    hand = tuple(cards or ())
    if len(hand) == size and all(_real(card) for card in hand):
        return hand
    return None


@dataclass(frozen=True)
class ReplayExchange:  # pylint: disable=too-many-instance-attributes  # one record per exchange
    """One player's exchange in one round, as far as the source establishes it.

    ``action_no`` is the hand-wide ``HandsActions`` number of the source action
    (``None`` for an unrecorded exchange). ``count`` is the number of cards
    replaced, ``None`` when unknown. ``discarded``, ``kept`` and
    ``replacements`` hold only cards the exchange frame shows; they are empty
    when the cards are hidden.
    """

    hand: str
    round: int
    street: str
    actor: str
    seat: int | None
    action_no: int | None
    status: str
    count: int | None
    discarded: tuple[str, ...] = ()
    kept: tuple[str, ...] = ()
    replacements: tuple[str, ...] = ()

    @property
    def badge(self) -> str:
        """The short seat marker: ``PAT``, ``D2``, ``D0`` or ``D?``."""
        if self.status == STATUS_PAT:
            return "PAT"
        if self.count is not None:
            return f"D{self.count}"
        return "D?"

    @property
    def certain(self) -> bool:
        """Whether the source states how many cards were replaced."""
        return self.status in {STATUS_PAT, STATUS_DRAW}


def exchange_support(hand: Any) -> str | None:
    """``None`` when the hand's exchanges are modelled, else why not.

    A non-Draw hand gives :data:`UNSUPPORTED_NOT_DRAW`; a Draw format outside
    :data:`SUPPORTED_DRAW_FORMATS` gives ``unsupported_variant:<category>``.
    A Draw game with a board (Drawmaha) is a different format: unsupported.
    """
    gametype = getattr(hand, "gametype", None) or {}
    if gametype.get("base") != "draw":
        return UNSUPPORTED_NOT_DRAW
    category = str(gametype.get("category") or "")
    if category not in SUPPORTED_DRAW_FORMATS or getattr(hand, "drawBoardStreets", None):
        return f"unsupported_variant:{category}"
    rounds = SUPPORTED_DRAW_FORMATS[category][1]
    actions = getattr(hand, "actions", None) or {}
    for street, number in DRAW_ROUNDS.items():
        if number > rounds and actions.get(street):
            return f"{UNSUPPORTED_ROUND_LIMIT}:{category}"
    return None


def hand_size(hand: Any) -> int:
    """The number of cards a player holds in a supported format."""
    category = str((getattr(hand, "gametype", None) or {}).get("category") or "")
    return SUPPORTED_DRAW_FORMATS[category][0]


def _hand_label(hand: Any) -> str:
    return str(getattr(hand, "handid", None) or getattr(hand, "dbid_hands", None) or "")


def _draw_count(value: Any, size: int) -> int | None:
    # Hand.addDiscard stores Decimal values. Never truncate a fractional
    # count or interpret a boolean as an observed exchange.
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        if not value.isascii() or not value.isdecimal():
            return None
        value = value.lstrip("0") or "0"
        if len(value) > len(str(size)):
            return None
        value = int(value)
    if isinstance(value, Decimal):
        if not value.is_finite() or not 0 <= value <= size or value != value.to_integral_value():
            return None
        value = int(value)
    if not isinstance(value, int) or not 0 <= value <= size:
        return None
    return value


def read_count(action: tuple[Any, ...], size: int = 5) -> tuple[str, int | None]:
    """The status and count a source draw action records, for a hand of ``size`` cards.

    A count outside 0..``size`` cannot be a draw of this format: unknown.
    """
    if len(action) < 2:
        return STATUS_UNKNOWN, None
    if action[1] == "stands pat":
        return STATUS_PAT, 0
    if action[1] != "discards":
        return STATUS_UNKNOWN, None
    count = _draw_count(action[2] if len(action) > 2 else None, size)
    if count is None:
        return STATUS_UNKNOWN, None
    if count == 0:
        return STATUS_RECORDED_ZERO, 0
    return STATUS_DRAW, count


def exchange_for_action(  # pylint: disable=too-many-arguments
    hand: Any,
    street: str,
    action: tuple[Any, ...],
    action_no: int,
    seat: int | None,
    before: Iterable[Any] | None,
    after: Iterable[Any] | None,
    discard_cards: Iterable[str] = (),
) -> ReplayExchange:
    """The exchange one source draw action records, with the cards its frame shows.

    ``before`` and ``after`` are the actor's cards on the frames just before and
    at the exchange, as the replayer shows them. Cards are reported only when
    both holdings are fully known; a count that conflicts with them keeps the
    count and drops the cards (the source wins, nothing is guessed).
    """
    size = hand_size(hand)
    status, count = read_count(action, size)
    actor = str(action[0])
    exchange = ReplayExchange(_hand_label(hand), DRAW_ROUNDS[street], street, actor, seat, action_no, status, count)
    previous = _known_hand(before, size)
    current = _known_hand(after, size)
    if count is None or previous is None or current is None:
        return exchange
    if status == STATUS_PAT and set(previous) != set(current):
        return exchange
    discarded = tuple(card for card in previous if card not in current)
    explicit = tuple(discard_cards)
    if explicit and set(explicit) != set(discarded):
        return exchange
    replacements = tuple(card for card in current if card not in previous)
    if count and len(discarded) != count:
        # A card thrown and drawn again cannot be told apart from a kept one.
        return exchange
    try:
        reconstructed = reconstruct_exchange(
            DrawExchangeKey(exchange.hand, str((getattr(hand, "gametype", None) or {}).get("category")), actor, street),
            count=count,
            hand_size=size,
            previous=previous,
            discarded=discarded,
            replacements=replacements,
            explicit_pat=status == STATUS_PAT,
            source_actions=(action_no,),
        )
    except ValueError:
        return exchange
    return ReplayExchange(
        exchange.hand,
        exchange.round,
        street,
        actor,
        seat,
        action_no,
        status,
        count,
        discarded=reconstructed.discarded,
        kept=reconstructed.kept,
        replacements=reconstructed.replacements,
    )


def unrecorded_exchange(hand: Any, street: str, actor: str, seat: int | None) -> ReplayExchange:
    """A live player with no exchange recorded in a round that was played."""
    return ReplayExchange(_hand_label(hand), DRAW_ROUNDS[street], street, actor, seat, None, STATUS_UNRECORDED, None)


def frame_exchanges(state: Any) -> dict[str, ReplayExchange]:
    """The exchanges a replay state shows: the current round's, by player."""
    exchanges: dict[str, ReplayExchange] = {}
    for player in getattr(state, "players", {}).values():
        exchange = getattr(player, "drawExchange", None)
        if exchange is not None:
            exchanges[player.name] = exchange
    return exchanges


def hand_exchanges(states: Iterable[Any]) -> tuple[ReplayExchange, ...]:
    """Every exchange of the hand, in the order the replay shows them."""
    seen: list[ReplayExchange] = []
    for state in states:
        for exchange in frame_exchanges(state).values():
            if exchange not in seen:
                seen.append(exchange)
    return tuple(seen)
