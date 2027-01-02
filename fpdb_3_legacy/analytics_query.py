"""Composable stat/filter query engine over the analytics rows (#297).

The analytics epic stores, per decision: the normalized event (#293), the
named situation (#294), the board it was made against (#295) and the sizing
distribution (#296). What it does not have -- and what this module is -- is a
way to *ask a question* of those rows without writing a dedicated Python
function and a dedicated SQL string per stat.

The engine has three composable pieces:

* **Filters** name a condition on one of the joined tables -- ``street``,
  ``position``, ``facing_3bet``, ``board_texture``, ``effective_stack_bb`` and
  so on -- and every filter carries its own SQL translation. A query is a
  dict of them, and they AND together.
* **Metrics** name what to compute over the filtered population. A frequency
  metric returns its numerator *and* denominator (the issue is explicit that a
  frequency without its sample size is a lie); profit metrics sum the
  per-hand-player money over the distinct players in the population.
* **Dimensions** name what to group by, from the same vocabulary as the
  filters.

The engine compiles that to parameterized SQL. Values never become SQL text --
every one is bound through the backend's placeholder -- and identifiers come
only from the registries in this file, so a filter or dimension name that is
not declared is a ``ValueError``, not a query. The compiled statement (and a
readable description of it) is returned for inspection, which is what #303's
research browser will show and what makes a result explainable.

Units are the event model's: money in cents, sizing and frequencies in basis
points, effective stack in hundredths of a big blind (``docs/action-event-model.md``).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Final

from .action_lines import BETTING_ACTIONS
from .action_lines import action_line as resolve_action_line
from .board_features import FLAG_BITS
from .bubble_factor_buckets import bubble_factor_bucket_expression
from .hand_provenance import statistics_eligibility_predicate, statistics_eligibility_sql
from .hand_state import BLOCKER_BITS, DRAW_BITS
from .holdem_classes import class_ids as holdem_class_ids
from .holdem_classes import holdem_class_expression
from .hud_day import SQL_TIME_FORMAT, as_utc
from .player_situations import BOARD_STREET_INDEX
from .sizing_buckets import bucket_case_expression
from .spr_buckets import spr_bucket_expression
from .stack_depth_buckets import stack_bucket_expression

# The source registry declares Hands as uppercase H. Table aliases can be
# case-sensitive on MySQL and MariaDB, so retain that spelling in every query.
_HAND_ELIGIBILITY = statistics_eligibility_predicate("H")

# ---------------------------------------------------------------------------
# Sources: the tables a query can join, and how.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Source:
    """One table in the FROM clause, its alias and its join clause.

    ``join`` is relative to the fact alias ``A`` (``HandsActions``); an empty
    join means the source *is* the base. ``requires`` names the sources that
    must be joined first -- board features join on the situation's street, so
    they cannot be added without it.
    """

    alias: str
    table: str
    join: str = ""
    requires: tuple[str, ...] = ()


# Declaration order is join order: a source is only ever appended after the
# sources it requires, which is why ``requires`` pointing at SI is enough.
SOURCES: Final[dict[str, _Source]] = {
    "A": _Source("A", "HandsActions"),
    "H": _Source("H", "Hands", "JOIN Hands H ON H.id = A.handId", ("A",)),
    "G": _Source("G", "Gametypes", "JOIN Gametypes G ON G.id = H.gametypeId", ("H",)),
    "S": _Source("S", "Sites", "JOIN Sites S ON S.id = G.siteId", ("G",)),
    "P": _Source("P", "Players", "JOIN Players P ON P.id = A.playerId", ("A",)),
    # A hand's tournament and its type (#447): LEFT, since a cash hand has neither.
    "T": _Source("T", "Tourneys", "LEFT JOIN Tourneys T ON T.id = H.tourneyId", ("H",)),
    "TT": _Source("TT", "TourneyTypes", "LEFT JOIN TourneyTypes TT ON TT.id = T.tourneyTypeId", ("T",)),
    "HP": _Source(
        "HP",
        "HandsPlayers",
        "LEFT JOIN HandsPlayers HP ON HP.handId = A.handId AND HP.playerId = A.playerId",
        ("A",),
    ),
    "SI": _Source(
        "SI",
        "HandsSituations",
        "LEFT JOIN HandsSituations SI ON SI.handId = A.handId AND SI.actionNo = A.actionNo",
        ("A",),
    ),
    # The postflop hand state of the acting player (#302), on the same key as the
    # situation: one row per *classified* decision, so the join is LEFT and a
    # decision with no cards shown simply has no state. That is the whole of
    # "unknown opponent cards are never classified": absence, not a bucket.
    "HS": _Source(
        "HS",
        "HandStates",
        "LEFT JOIN HandStates HS ON HS.handId = A.handId AND HS.actionNo = A.actionNo",
        ("A",),
    ),
    # The first board only: a run-it-twice hand stores a second set of rows and
    # joining it would double every decision. ``board_run`` can be added later
    # without changing this: the primary board is boardId 1.
    "BF": _Source(
        "BF",
        "BoardFeatures",
        "LEFT JOIN BoardFeatures BF ON BF.handId = A.handId AND BF.boardId = 1"
        " AND BF.streetName = SI.streetName",
        ("SI",),
    ),
    # A preflop tournament decision's bubble factor (#446), on the situation's key.
    # Only decisions fpdb could price have a row: the join is LEFT and a missing
    # row is the "not known" band, never a factor of 1.
    "IB": _Source(
        "IB",
        "ActionBubbleFactors",
        "LEFT JOIN ActionBubbleFactors IB ON IB.handId = A.handId AND IB.actionNo = A.actionNo",
        ("A",),
    ),
    # The hand state of the player whose bet this decision faces (#1060), on the
    # same hand and the same street. The asymmetry is the point: a responder's
    # cards are unknown exactly when they would explain a fold, while the
    # bettor's are known whenever the hand was classified. ``SI.facingPosition``
    # names the bettor's seat, and the subquery pins that player's *first*
    # classified action of the street, so the join yields at most one row per
    # decision -- hand state is constant within a street (same hole cards, same
    # board), so any row would carry the same features, and picking one keeps the
    # decision count from fanning out. The ``<> A.playerId`` guard keeps a site
    # that records no facing seat from joining a decision to itself.
    "FHS": _Source(
        "FHS",
        "HandStates",
        "LEFT JOIN HandStates FHS ON FHS.handId = A.handId AND FHS.street = A.street"
        " AND FHS.actionNo = (SELECT MIN(F2.actionNo) FROM HandStates F2"
        " JOIN HandsSituations FSI ON FSI.handId = F2.handId AND FSI.actionNo = F2.actionNo"
        " WHERE F2.handId = A.handId AND F2.street = A.street"
        " AND FSI.position = SI.facingPosition AND F2.playerId <> A.playerId)",
        ("A", "SI"),
    ),
}

BASE_ALIAS: Final = "A"


# ---------------------------------------------------------------------------
# The cutoff: what "before" means (#985).
# ---------------------------------------------------------------------------

#: The one chronology the fact rows carry, and the only one a cutoff may name.
PROVENANCE_START_TIME: Final = "start_time"


@dataclass(frozen=True)
class Cutoff:
    """An instant a population stops at: only hands that started *before* it.

    ``H.startTime`` is the only chronology the rows carry. ``Hands.id`` follows
    the order of import -- a hand played yesterday but imported today has a
    higher id than a hand played this morning -- so an id range is never a time
    bound, and a query that carries a cutoff refuses one (see
    :func:`_cutoff_condition`).

    The bound is **strict**. The hand that starts exactly at the cutoff, and
    every hand sharing that timestamp, is outside the population: a tie cannot
    be ordered without a second chronology nobody stores, and guessing it would
    let a point-in-time read see a hand it cannot have seen. Hands with no
    start time are excluded for the same reason -- ``NULL < x`` is not true.

    ``provenance`` names where the instant came from, so a caller can tell a
    hand's own start time from a derived anchor. Only ``start_time`` is
    implemented: a provenance this module cannot compile is refused rather than
    silently read as the hand's start.
    """

    start_time: datetime
    provenance: str = PROVENANCE_START_TIME


def bound_value(value: datetime | str) -> str:
    """A timestamp as the rows store it: naive UTC, seconds resolution.

    A string is passed through unchanged so a caller that already holds the
    stored form (a replayed hand's own ``startTime`` column) does not lose
    precision to a round trip through :class:`datetime`.
    """
    if isinstance(value, datetime):
        return as_utc(value).strftime(SQL_TIME_FORMAT)
    return str(value)


def cutoff_condition(cutoff: Cutoff, placeholder: str) -> tuple[str, list[Any]]:
    """The strict-before predicate, as (SQL fragment, bound parameters).

    Written against the ``H`` source so every path that compiles it joins
    ``Hands``, and bound through the caller's placeholder so it is one statement
    on SQLite, PostgreSQL and MySQL alike.
    """
    if cutoff.provenance != PROVENANCE_START_TIME:
        raise ValueError(
            f"Unknown cutoff provenance {cutoff.provenance!r}; the rows only carry {PROVENANCE_START_TIME!r}",
        )
    return f"H.startTime < {placeholder}", [bound_value(cutoff.start_time)]


#: Filters that bound a population by ``Hands.id``: import order, never time.
_IMPORT_ORDER_FILTERS: Final[frozenset[str]] = frozenset({"hand_id_to"})


def _cutoff_condition(
    query: Query,
    placeholder: str,
) -> tuple[str, list[Any]] | None:
    """The mandatory strict-before condition of a query, or ``None``.

    It is compiled here, from the query's own ``cutoff`` field, rather than
    merged into ``filters``: a filter dict is something a caller composes and can
    replace, so a bound expressed as a filter could be dropped by the next
    composition step and silently widen the population. A field on a frozen
    query survives every ``dataclasses.replace`` that carries it, and every
    compiled path below ANDs it in whether or not the caller's filters mention a
    date at all.
    """
    cutoff = query.cutoff
    if cutoff is None:
        return None
    offenders = sorted(_IMPORT_ORDER_FILTERS & (set(query.filters) | set(query.numerator)))
    if offenders:
        raise ValueError(
            f"A cutoff population cannot be bounded by {offenders[0]!r}: it follows the order of import, "
            "not chronology. Bound it with Cutoff.start_time.",
        )
    condition, params = cutoff_condition(cutoff, placeholder)
    return f"({condition})", params


def _expand_sources(aliases: Iterable[str]) -> list[str]:
    """Close a set of aliases under ``requires``, in declaration order."""
    needed: set[str] = set()
    stack = list(aliases)
    while stack:
        alias = stack.pop()
        if alias in needed:
            continue
        if alias not in SOURCES:
            raise ValueError(f"Unknown query source: {alias!r}")
        needed.add(alias)
        stack.extend(SOURCES[alias].requires)
    return [alias for alias in SOURCES if alias in needed]


def _from_clause(needed: Sequence[str]) -> str:
    """The FROM clause for a closed alias set, base first and joins in order."""
    parts = [f"FROM {SOURCES[BASE_ALIAS].table} A"]
    for alias in needed:
        join = SOURCES[alias].join
        if join:
            parts.append(join)
    return "\n  ".join(parts)


# ---------------------------------------------------------------------------
# Value coercion: what a caller may write, and the shape it takes in SQL.
# ---------------------------------------------------------------------------


def _as_list(value: Any) -> list[Any]:
    """One value or a collection of values, as a list (strings stay whole)."""
    if isinstance(value, (str, bytes)):
        return [value]
    if isinstance(value, (list, tuple, set, frozenset)):
        return list(value)
    return [value]


def _as_range(value: Any) -> tuple[Any, Any]:
    """A ``[low, high]`` pair, either end optional (``None`` means unbounded)."""
    if isinstance(value, Mapping):
        return value.get("min"), value.get("max")
    if isinstance(value, (list, tuple)) and len(value) == 2:
        return value[0], value[1]
    raise ValueError(f"A range filter needs [low, high] or {{min, max}}, not {value!r}")


# Button-relative seat names, as the hand viewer spells them: 0 is the button,
# the numbers count backwards through the late seats, and the blinds are the
# two negatives the event model already uses.
POSITION_CODES: Final[dict[str, int]] = {
    "btn": 0,
    "bu": 0,
    "button": 0,
    "d": 0,
    "co": 1,
    "cutoff": 1,
    "hj": 2,
    "hijack": 2,
    "lj": 3,
    "lojack": 3,
    "mp": 4,
    "mp1": 4,
    "mp2": 5,
    "utg": 6,
    "sb": -1,
    "small blind": -1,
    "smallblind": -1,
    "bb": -2,
    "big blind": -2,
    "bigblind": -2,
}


def _seat_role_column(alias: str) -> str:
    """Map the small blind to the button when only two players were dealt in."""
    if alias != "A" and not (alias.startswith("L") and alias[1:].isascii() and alias[1:].isdigit()):
        raise ValueError("Unexpected action table alias")
    return (
        f"(CASE WHEN {alias}.position = -1 AND EXISTS "  # nosec B608  # nosemgrep
        f"(SELECT 1 FROM Hands RH WHERE RH.id = {alias}.handId AND RH.seats = 2) "
        f"THEN 0 ELSE {alias}.position END)"
    )

# The words a sizing filter may be written in. Per cent of the pot is what a
# player says out loud; basis points are what the rows store.
_PCT_TO_BP: Final = 100


def _positions(values: Any) -> list[int]:
    """Position names or codes to the integer codes the rows store."""
    out: list[int] = []
    for value in _as_list(values):
        if isinstance(value, bool):
            raise ValueError(f"Not a position: {value!r}")
        if isinstance(value, int):
            out.append(value)
            continue
        text = str(value).strip().lower()
        if text in POSITION_CODES:
            out.append(POSITION_CODES[text])
            continue
        try:
            out.append(int(text))
        except ValueError:
            raise ValueError(
                f"Unknown position {value!r}; use a code or one of {sorted(POSITION_CODES)}",
            ) from None
    return out


def _to_bp(values: Any) -> list[int]:
    """Per-cent sizing bounds to the basis points the rows store."""
    out: list[int] = []
    for value in values:
        if value is None:
            out.append(None)  # type: ignore[arg-type]  # an unbounded range end
            continue
        out.append(int(round(float(value) * _PCT_TO_BP)))
    return out


_SINGLE_DRAW_CATEGORIES: Final = ("27_1draw", "a5_1draw", "fivedraw")
_TRIPLE_DRAW_CATEGORIES: Final = (
    "27_3draw",
    "a5_3draw",
    "badugi",
    "badacey",
    "badeucey",
)
_FOUR_CARD_DRAW_CATEGORIES: Final = ("badugi",)
_FIVE_CARD_DRAW_CATEGORIES: Final = tuple(
    category
    for category in _SINGLE_DRAW_CATEGORIES + _TRIPLE_DRAW_CATEGORIES
    if category not in _FOUR_CARD_DRAW_CATEGORIES
) + ("drawmaha", "drawmaha_high", "drawmaha_captain")


def _sql_values(values: tuple[str, ...]) -> str:
    """Render the fixed game-category constants used by draw capability guards."""
    return ", ".join("'" + value.replace("'", "''") + "'" for value in values)


# HandActions.street preserves the structural draw round for supported draw
# parsers (DRAWONE=1, DRAWTWO=2, DRAWTHREE=3). Counting prior player events
# silently renumbers a later round when an intermediate round is missing.
# Drawmaha parsers currently persist draw decisions without a reliable distinct
# street index, so those rows deliberately remain UNKNOWN in this SQL catalog.
_DRAW_ORDINAL: Final = "A.street"
_DRAW_LEGAL_ROUND_PREDICATE: Final = (
    f"((G.category IN ({_sql_values(_SINGLE_DRAW_CATEGORIES)}) AND {_DRAW_ORDINAL} = 1) OR "
    f"(G.category IN ({_sql_values(_TRIPLE_DRAW_CATEGORIES)}) AND {_DRAW_ORDINAL} BETWEEN 1 AND 3))"
)
_DRAW_NUMBER_CASE: Final = (
    "CASE WHEN G.base = 'draw' AND A.actionType IN ('discards', 'stands pat') "
    f"AND {_DRAW_LEGAL_ROUND_PREDICATE} THEN {_DRAW_ORDINAL} ELSE NULL END"
)

_DRAW_LEGAL_EXCHANGE_PREDICATE: Final = (
    f"((G.category IN ({_sql_values(_FOUR_CARD_DRAW_CATEGORIES)}) "
    "AND A.numDiscarded BETWEEN 1 AND 4) OR "
    f"(G.category IN ({_sql_values(_FIVE_CARD_DRAW_CATEGORIES)}) "
    "AND A.numDiscarded BETWEEN 1 AND 5))"
)
_DRAW_RECORDED_EXCHANGE_PREDICATE: Final = (
    f"((G.category IN ({_sql_values(_FOUR_CARD_DRAW_CATEGORIES)}) "
    "AND A.numDiscarded BETWEEN 0 AND 4) OR "
    f"(G.category IN ({_sql_values(_FIVE_CARD_DRAW_CATEGORIES)}) "
    "AND A.numDiscarded BETWEEN 0 AND 5))"
)

# The grouped dimension remains backward compatible. Scalar rates and means
# use this stricter companion so a zero-valued discard is UNKNOWN, not PAT.
_DRAW_CARDS_DRAWN_CASE: Final = (
    "CASE WHEN G.base = 'draw' AND A.actionType = 'stands pat' THEN 0 "
    "WHEN G.base = 'draw' AND A.actionType = 'discards' "
    f"AND {_DRAW_RECORDED_EXCHANGE_PREDICATE} "
    "THEN A.numDiscarded ELSE NULL END"
)
_DRAW_COUNT_KNOWN_CASE: Final = (
    "CASE WHEN G.base = 'draw' AND A.actionType = 'stands pat' "
    f"AND {_DRAW_LEGAL_ROUND_PREDICATE} THEN TRUE "
    "WHEN G.base = 'draw' AND A.actionType = 'discards' "
    f"AND {_DRAW_LEGAL_ROUND_PREDICATE} AND {_DRAW_LEGAL_EXCHANGE_PREDICATE} "
    "THEN TRUE ELSE FALSE END"
)
_DRAW_COUNT_KNOWN_PREDICATE: Final = (
    "(G.base = 'draw' AND A.actionType = 'stands pat' "
    f"AND {_DRAW_LEGAL_ROUND_PREDICATE}) OR "
    "(G.base = 'draw' AND A.actionType = 'discards' "
    f"AND {_DRAW_LEGAL_ROUND_PREDICATE} AND {_DRAW_LEGAL_EXCHANGE_PREDICATE})"
)


# ---------------------------------------------------------------------------
# Filters.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Filter:
    """One composable condition: where it reads, and how a value becomes SQL.

    ``kind`` picks the translation: ``scalar`` (equality), ``set`` (IN),
    ``range`` (inclusive bounds, either optional), ``bool`` (a boolean column),
    ``null_check`` (a foreign key: True means "set", False "null"),
    ``hero`` (a nullable situation boolean where False keeps unknown rows),
    ``identity_set`` (an OR of site/name pairs),
    ``stake_set`` (an OR of limit type/big blind pairs),
    ``flagset``/``flagset_all``/``flagset_none`` (a bitmask column matched
    against named flags -- any, all or none of them) and ``pattern``
    (JSON text containing a quoted word, e.g. a situation label).
    """

    column: str
    aliases: tuple[str, ...]
    kind: str = "scalar"
    coerce: Any = None
    # The flag vocabulary a ``flagset`` filter matches against, and what to call
    # it when a name is not in it. ``None`` means the board texture flags.
    bits: Mapping[str, int] | None = None
    vocabulary: str = "board flag"


def _flag_bits(names: Any, bits: Mapping[str, int] | None = None, vocabulary: str = "board flag") -> list[int]:
    """Named texture/runout flags to their bits, refusing unknown names.

    ``bits`` is the vocabulary the column was written with -- the board texture
    flags (#295) or the draw and blocker flags of a hand state (#302). A filter
    that guessed the wrong vocabulary would match bits that mean something else
    entirely, so an unknown name is refused rather than silently zero.
    """
    known = bits if bits is not None else FLAG_BITS
    out: list[int] = []
    for name in _as_list(names):
        key = str(name).strip().lower()
        if key not in known:
            raise ValueError(f"Unknown {vocabulary} {name!r}; known: {sorted(known)}")
        out.append(known[key])
    return out


FILTERS: Final[dict[str, _Filter]] = {
    # -- hand / game identity ----------------------------------------------
    "site": _Filter("S.name", ("S",), "set"),
    "site_id": _Filter("G.siteId", ("G",), "set"),
    "game": _Filter("G.category", ("G",), "set"),
    "game_base": _Filter("G.base", ("G",), "set"),
    # First-in completion window on third street. The denominator consists of
    # player decisions before the first voluntary call/completion/raise; forced
    # bring-ins are posts, not choices. Prior folds do not close this window.
    "stud_first_in": _Filter(
        "(A.actionType <> 'bringin' AND NOT EXISTS (SELECT 1 FROM HandsActions prior "
        "WHERE prior.handId = A.handId AND prior.street = A.street "
        "AND prior.actionNo < A.actionNo "
        "AND lower(prior.actionType) IN ('calls', 'completes', 'raises')))",
        ("A",), "bool",
    ),
    # PokerStars Stud/Razz encodes a completion as a raise-to the opening
    # small bet. Only count the exact full amount after a forced bring-in;
    # larger raises and other native raise records are not relabeled.
    "stud_cfi_completion_event": _Filter(
        "(A.actionType = 'completes' OR (A.actionType = 'raises' "
        "AND G.smallBlind > 0 AND A.raiseTo = G.smallBlind "
        "AND EXISTS (SELECT 1 FROM HandsActions forced "
        "WHERE forced.handId = A.handId AND forced.street = A.street "
        "AND forced.actionNo < A.actionNo "
        "AND lower(forced.actionType) IN ('bringin', 'bring-in', 'bring in'))))",
        ("A", "G"), "bool",
    ),
    "limit": _Filter("G.limitType", ("G",), "set"),
    "currency": _Filter("G.currency", ("G",), "set"),
    # A stake is a (limit type, big blind) pair: separate ``limit`` and
    # ``big_blind`` filters would turn "NL2 and PL10" into NL10 and PL2 too (#971).
    "stakes": _Filter("G.limitType", ("G",), "stake_set"),
    "tournament": _Filter("H.tourneyId", ("H",), "null_check"),
    "tournament_id": _Filter("H.tourneyId", ("H",), "set"),
    # Knockout tournaments (#447). "Not a knockout" keeps the hands whose type does not say.
    "knockout": _Filter("TT.knockout", ("TT",), "bool_lenient"),
    "big_blind": _Filter("G.bigBlind", ("G",), "range"),
    "stake_bb": _Filter("G.bigBlind", ("G",), "range"),
    "seats": _Filter("H.seats", ("H",), "range"),
    "max_seats": _Filter("G.maxSeats", ("G",), "range"),
    "single_board": _Filter("H.id", ("H",), "single_board"),
    "bomb_pot": _Filter("H.bombPot", ("H",), "range"),
    "splash_pot": _Filter("H.splashPot", ("H",), "range"),
    "session": _Filter("H.sessionId", ("H",), "set"),
    "hand_id": _Filter("A.handId", ("A",), "set"),
    # A hand-id range, for callers that scan forward from a watermark instead
    # of naming every id: the incremental aggregate cache (#304) does exactly
    # that after an import.
    "hand_id_from": _Filter("A.handId", ("A",), "range_low"),
    "hand_id_to": _Filter("A.handId", ("A",), "range_high"),
    "date_from": _Filter("H.startTime", ("H",), "range_low"),
    "date_to": _Filter("H.startTime", ("H",), "range_high"),
    # The strict upper bound on a hand's start time, for a population anchored
    # to an instant: the hand that starts at the bound, and every tie with it, is
    # out. ``date_to`` above stays inclusive -- it answers "on that day", which
    # is a different question, and renaming it would silently change every report
    # that already asks it (#985).
    "hand_before": _Filter("H.startTime", ("H",), "before"),
    # -- who ---------------------------------------------------------------
    "player": _Filter("P.name", ("P",), "set"),
    "players": _Filter("P.name", ("P",), "set"),
    "player_id": _Filter("P.id", ("P",), "set"),
    # A linked identity is a (site, alias) pair, not a bare name: the same
    # screen name on two rooms is two different people. The filter is an OR of
    # pairs, which is why it needs its own kind rather than the ``set`` shape.
    "identity": _Filter("P.name", ("P", "S"), "identity_set"),
    "hero": _Filter("SI.isHero", ("SI",), "hero"),
    # -- manual review (#979): the hands the user bookmarked, reviewed or tagged.
    # Correlated EXISTS on the hand, never a join: a hand with two tags counts once.
    "favorite": _Filter("H.id", ("H", "G"), "review"),
    "review_status": _Filter("H.id", ("H", "G"), "review"),
    "hand_tag_any": _Filter("H.id", ("H", "G"), "review"),
    "hand_tag_all": _Filter("H.id", ("H", "G"), "review"),
    # -- seat / stack ------------------------------------------------------
    "position": _Filter("A.position", ("A",), "set", _positions),
    "seat_role": _Filter(_seat_role_column("A"), ("A",), "set", _positions),
    "opponent_position": _Filter("SI.facingPosition", ("SI",), "set", _positions),
    "relative_position": _Filter("A.relativePosition", ("A",), "range"),
    "in_position": _Filter("A.inPosition", ("A",), "bool"),
    "effective_stack_bb": _Filter("A.effectiveStackBB", ("A",), "range"),
    "effective_stack": _Filter("A.effectiveStack", ("A",), "range"),
    "stack_bucket": _Filter("SI.stackBucket", ("SI",), "set"),
    # The tournament bands over the same effective stack the range filter
    # reads: a depth is a band in an MTT, and short/medium/deep is too
    # coarse to tell 12 big blinds from 22 (#369).
    "effective_stack_bucket": _Filter(stack_bucket_expression("A."), ("A",), "set"),
    "spr": _Filter("A.sprBefore", ("A",), "range"),
    # The banded form of the same column: a panel groups by bands, a query
    # narrows by them, and both read the one CASE expression (#368).
    "spr_bucket": _Filter(spr_bucket_expression("A."), ("A",), "set"),
    # What an all-in risks in prize equity, banded (#446): sit-and-go and Spin decisions only.
    "bubble_factor_bucket": _Filter(bubble_factor_bucket_expression("IB."), ("IB",), "set"),
    "players_in_hand": _Filter("A.playersInHand", ("A",), "range"),
    "multiway": _Filter("SI.multiway", ("SI",), "bool"),
    # -- street / pot ------------------------------------------------------
    "street": _Filter("SI.streetName", ("SI",), "set"),
    "street_index": _Filter("A.street", ("A",), "range"),
    # A draw opportunity exists only in draw games when the player reached the
    # draw and the action stream records an explicit discard or stand-pat
    # decision. Irish Poker, for example, records a mandatory discard on the
    # Hold'em turn and must not be counted as draw round two.
    "draw_number": _Filter(
        _DRAW_NUMBER_CASE,
        ("A", "G"), "range",
    ),
    # A stored zero is a known stand-pat; an absent/invalid discard count is
    # unknown (not zero). Do not impose a game-wide maximum discard count.
    "cards_drawn": _Filter(
        _DRAW_CARDS_DRAWN_CASE,
        ("A", "G"), "range",
    ),
    # Boolean companion used by scalar draw definitions: unknown discard counts
    # stay outside the known-rate denominator and can be counted separately.
    "draw_count_known": _Filter(
        _DRAW_COUNT_KNOWN_CASE,
        ("A", "G"), "bool",
    ),
    "pot_type": _Filter("SI.potType", ("SI",), "set"),
    "pot_before": _Filter("A.potBefore", ("A",), "range"),
    "to_call": _Filter("A.toCall", ("A",), "range"),
    "pot_odds_bp": _Filter("SI.potOddsBp", ("SI",), "range"),
    # -- role / aggressor --------------------------------------------------
    "role": _Filter("SI.role", ("SI",), "set"),
    "is_aggressor": _Filter("SI.isAggressor", ("SI",), "bool"),
    "is_preflop_aggressor": _Filter("SI.isPreflopAggressor", ("SI",), "bool"),
    "is_previous_aggressor": _Filter("SI.isPreviousAggressor", ("SI",), "bool"),
    "in_position_vs_previous_aggressor": _Filter(
        "SI.inPositionVsPreviousAggressor", ("SI",), "bool",
    ),
    "in_position_vs_facing": _Filter("SI.inPositionVsFacing", ("SI",), "bool"),
    "facing_all_in": _Filter("SI.facingAllIn", ("SI",), "bool"),
    # -- actions -----------------------------------------------------------
    "action_taken": _Filter("A.actionType", ("A",), "set"),
    # Hand-player outcomes are joined by the same (hand, player) key as the
    # action row. These filters support distinct-hand decision frequencies;
    # do not count one result once per action when a player called more than
    # once on the final street.
    "showdown_seen": _Filter("HP.sawShowdown", ("HP",), "bool"),
    "showdown_win": _Filter("HP.wonAtSD", ("HP",), "bool"),
    "action_faced": _Filter("A.facingActionType", ("A",), "set"),
    "response": _Filter("SI.response", ("SI",), "set"),
    "all_in": _Filter("A.allIn", ("A",), "bool"),
    "situation": _Filter("SI.labels", ("SI",), "label"),
    "primary_situation": _Filter("SI.primaryLabel", ("SI",), "set"),
    "situation_group": _Filter("SI.groupName", ("SI",), "set"),
    "enum_key": _Filter("SI.enumKey", ("SI",), "set"),
    "enum_response": _Filter("SI.enumResponse", ("SI",), "set"),
    "raisers_before": _Filter("SI.raisesBefore", ("SI",), "range"),
    # -- hole cards --------------------------------------------------------
    # The 169 Hold'em classes, as the canonical id of ``Card.twoStartCards``
    # (#301). The filter takes labels or ids, and the same expression answers
    # both, so a grid cell and a drill-down cannot disagree about a class.
    "starting_hand": _Filter(holdem_class_expression("HP."), ("HP",), "set", holdem_class_ids),
    # Whether the pot-winning hand was shown at all. A range over hands whose
    # cards were never revealed is not a range: this is how a caller says "only
    # the cards that actually exist", without the engine inventing any.
    "hole_cards_known": _Filter("(HP.card1 > 0 AND HP.card2 > 0)", ("HP",), "bool"),
    # -- sizing ------------------------------------------------------------
    "sizing_bp": _Filter("A.sizingBp", ("A",), "range"),
    "facing_sizing_bp": _Filter("A.facingSizingBp", ("A",), "range"),
    # The bucket *names* #296 groups by, as filters. Grouping by a bucket and
    # then asking for the hands in one row is the drill-down of a sizing
    # distribution (#300), and it must select the same rows the histogram
    # counted, so the two read the same CASE expression.
    "sizing_bucket": _Filter(bucket_case_expression("sizingBp", qualifier="A."), ("A",), "set"),
    "facing_sizing_bucket": _Filter(
        bucket_case_expression("facingSizingBp", qualifier="A."), ("A",), "set",
    ),
    "bet_sizing_pct": _Filter("A.sizingBp", ("A",), "range_pct"),
    "facing_sizing_pct": _Filter("A.facingSizingBp", ("A",), "range_pct"),
    # -- board -------------------------------------------------------------
    "board_rank": _Filter("BF.rankBucket", ("BF",), "set"),
    "board_suit": _Filter("BF.suitStructure", ("BF",), "set"),
    "board_pairing": _Filter("BF.pairing", ("BF",), "set"),
    "board_connectivity": _Filter("BF.connectivity", ("BF",), "set"),
    "board_present": _Filter("BF.handId", ("BF",), "null_check"),
    "board_texture": _Filter("BF.textureMask", ("BF",), "flagset"),
    "board_texture_all": _Filter("BF.textureMask", ("BF",), "flagset_all"),
    "board_runout": _Filter("BF.runoutMask", ("BF",), "flagset"),
    "board_street": _Filter("BF.street", ("BF",), "range"),
    # -- hand state (#302) -------------------------------------------------
    # What the acting player was holding, from the classifier's own vocabulary.
    # The two masks read the same bits the stored rows were written with, so a
    # filter and the composition report over the same column cannot disagree
    # about which decisions a draw contains.
    "made_hand": _Filter("HS.madeHand", ("HS",), "set"),
    "made_hand_rank": _Filter("HS.madeHandRank", ("HS",), "range"),
    "pair_detail": _Filter("HS.pairDetail", ("HS",), "set"),
    "nutness": _Filter("HS.nutness", ("HS",), "set"),
    "nutness_beats": _Filter("HS.nutnessBeats", ("HS",), "range"),
    "nutness_holdings": _Filter("HS.nutnessHoldings", ("HS",), "range"),
    "draw": _Filter("HS.drawsMask", ("HS",), "flagset", bits=DRAW_BITS, vocabulary="draw"),
    "draw_all": _Filter("HS.drawsMask", ("HS",), "flagset_all", bits=DRAW_BITS, vocabulary="draw"),
    "draw_none": _Filter("HS.drawsMask", ("HS",), "flagset_none", bits=DRAW_BITS, vocabulary="draw"),
    "blocker": _Filter("HS.blockersMask", ("HS",), "flagset", bits=BLOCKER_BITS, vocabulary="blocker"),
    "blocker_all": _Filter("HS.blockersMask", ("HS",), "flagset_all", bits=BLOCKER_BITS, vocabulary="blocker"),
    "blocker_none": _Filter("HS.blockersMask", ("HS",), "flagset_none", bits=BLOCKER_BITS, vocabulary="blocker"),
    "hand_state_street": _Filter("HS.streetName", ("HS",), "set"),
    # Whether this decision was classified at all. False is "the cards were never
    # known, or there was no board yet" -- one fact, and the population an
    # honest range-composition has to report rather than hide.
    "hand_state_known": _Filter("HS.madeHand", ("HS",), "null_check"),
    # -- the player this decision faces (#1060) ----------------------------
    # The bettor's *own* hand state, in the same vocabulary: a river study reads
    # a responder's fold rate against what the bettor is known to hold, never
    # against the responder's unknown cards.
    "facing_hand_state_known": _Filter("FHS.madeHand", ("FHS",), "null_check"),
    "facing_made_hand": _Filter("FHS.madeHand", ("FHS",), "set"),
    "facing_nutness": _Filter("FHS.nutness", ("FHS",), "set"),
    "facing_blocker": _Filter("FHS.blockersMask", ("FHS",), "flagset", bits=BLOCKER_BITS, vocabulary="blocker"),
    "facing_blocker_all": _Filter(
        "FHS.blockersMask", ("FHS",), "flagset_all", bits=BLOCKER_BITS, vocabulary="blocker",
    ),
    "facing_blocker_none": _Filter(
        "FHS.blockersMask", ("FHS",), "flagset_none", bits=BLOCKER_BITS, vocabulary="blocker",
    ),
    # -- the exact ordered action history (#1060) --------------------------
    # A named line from ``action_lines``. Every step compiles to an action of the
    # same hand with a lower action number than the decision, so the ordering
    # constraint *is* the no-future-information rule: a cohort defined by a line
    # can only name what the actor had already seen.
    "action_line": _Filter("A.handId", ("A",), "action_line"),
    # Whether this decision is the actor's *first* on its street: the opportunity
    # a bet-or-check study is about. Without it, a line that runs through the
    # actor's own bet also matches the same player's answer to a raise on that
    # street, which is a different spot and a different denominator.
    "first_action_on_street": _Filter("A.actionNo", ("A",), "first_on_street"),
}

# Filters whose value is a label present in the situation's JSON ``labels``
# text. The pattern is bound as a parameter -- the word is never concatenated
# into the SQL -- so a label name cannot smuggle syntax.
_LABEL_PATTERN: Final = '%"{}"%'


def _set_fragment(column: str, values: list[Any], placeholder: str) -> tuple[list[str], list[Any]]:
    """Equality for one value, ``IN`` for several, no rows for an empty set."""
    if not values:
        return ["1=0"], []
    if len(values) == 1:
        return [f"{column} = {placeholder}"], [values[0]]
    marks = ", ".join(placeholder for _ in values)
    return [f"{column} IN ({marks})"], list(values)


def _range_fragment(column: str, low: Any, high: Any, placeholder: str) -> tuple[list[str], list[Any]]:
    """Inclusive bounds, either end optional."""
    fragments: list[str] = []
    params: list[Any] = []
    if low is not None:
        fragments.append(f"{column} >= {placeholder}")
        params.append(low)
    if high is not None:
        fragments.append(f"{column} <= {placeholder}")
        params.append(high)
    return (["(" + " AND ".join(fragments) + ")"] if fragments else []), params


def _range_for(
    kind: str,
    column: str,
    value: Any,
    placeholder: str,
) -> tuple[list[str], list[Any]]:
    """A range filter in its four shapes: pair, pair of per cents, or one bound."""
    if kind == "range_low":
        return _range_fragment(column, value, None, placeholder)
    if kind == "range_high":
        return _range_fragment(column, None, value, placeholder)
    low, high = _as_range(value)
    if kind == "range_pct":
        low, high = _to_bp((low, high))
    return _range_fragment(column, low, high, placeholder)


def _flag_fragment(
    column: str,
    kind: str,
    value: Any,
    spec: _Filter | None = None,
) -> tuple[list[str], list[Any]]:
    """Named flags matched against a bitmask column, in the filter's vocabulary.

    Three shapes: any of the named bits, all of them, or none of them. ``None``
    is what a caller asks for with ``True`` -- "no draw at all" is a real
    population, and it is the one a share of *something* has to be subtracted
    from, so it is a filter rather than arithmetic on two other results.
    """
    spec = spec or _Filter(column, ())
    known = spec.bits if spec.bits is not None else FLAG_BITS
    bits = list(known.values()) if kind == "flagset_none" and value is True else _flag_bits(
        value,
        spec.bits,
        spec.vocabulary,
    )
    if not bits:
        # Nothing named: "any of nothing" matches nothing, "none of nothing"
        # excludes nothing.
        return (["1=1"], []) if kind == "flagset_none" else (["1=0"], [])
    if kind == "flagset_none":
        mask = 0
        for bit in bits:
            mask |= bit
        return [f"({column} & {mask}) = 0"], []
    joiner = " AND " if kind == "flagset_all" else " OR "
    fragments = [f"({column} & {bit}) <> 0" for bit in bits]
    return ["(" + joiner.join(fragments) + ")"], []


def _line_conditions(line: Any, placeholder: str) -> tuple[str, list[str], list[Any]]:
    """One named line as a FROM list, the conditions its rows must meet, params.

    All the steps sit in one subquery: each action row is pinned to the same
    hand, to its own street, action and seat, and to a lower ``actionNo`` than
    the decision, with each step after a higher one than the step before it.

    Rising action numbers alone make a line a *subsequence*, and a subsequence is
    the wrong reading of an action history: a flop of check-bet-raise-re-raise-call
    would still contain the check, the bet and a call, so a "two barrels" study
    would file a raised pot under its bet-call population. The conditions below
    therefore also say that the line is *complete* on every street it names: no
    other betting action sits before its first step, between two of its steps, or
    after its last step -- and, on the street the decision is on, nothing sits
    between the line and the decision itself. Only folds are allowed in those
    gaps: another seat folding before the opener does not change the spot, while
    a call or a raise does.

    Sibling subqueries cannot see each other's aliases, and one subquery is also
    what lets the planner use the hand's own index for every step.
    """
    aliases = [f"L{index}" for index in range(len(line.steps))]
    conditions: list[str] = []
    params: list[Any] = []
    for index, (alias, step) in enumerate(zip(aliases, line.steps)):
        conditions.extend(
            [
                f"{alias}.handId = A.handId",
                f"{alias}.street = {placeholder}",
                f"{alias}.actionType = {placeholder}",
                f"{alias}.actionNo < A.actionNo",
            ],
        )
        params.extend([BOARD_STREET_INDEX[step.street], step.action])
        if step.position is not None:
            column = _seat_role_column(alias) if line.strict_postflop else f"{alias}.position"
            conditions.append(f"{column} = {placeholder}")
            params.append(_positions([step.position])[0])
        if step.exact_pot_bet:
            # Compare original integer money units. A rounded basis-point value
            # alone can turn a short bet into a pot bet. An all-in bettor has
            # no further raise available to the responder, so that exposure
            # belongs to a separately classified population.
            conditions.extend(
                [
                    f"{alias}.potBefore > 0",
                    f"{alias}.potAfter - {alias}.potBefore = {alias}.potBefore",
                    f"{alias}.sizingBp = 10000",
                    f"{alias}.allIn IS FALSE",
                ],
            )
        previous = line.steps[index - 1] if index else None
        if previous is not None:
            conditions.append(f"{alias}.actionNo > {aliases[index - 1]}.actionNo")
            # Consecutive steps of one street are adjacent in it; a step that
            # opens a new street means the previous street ended with the step
            # before it. Both are the same gap test, with the decision as the
            # upper bound -- an earlier street is always numbered below it.
            gap, gap_params = _no_betting_action(
                previous.street,
                f"{aliases[index - 1]}.actionNo",
                f"{alias}.actionNo" if previous.street == step.street else "A.actionNo",
                placeholder,
                include_folds=line.strict_postflop and previous.street != "preflop",
            )
            conditions.append(gap)
            params.extend(gap_params)
        if previous is None or previous.street != step.street:
            # The first step of a street is that street's first betting action.
            gap, gap_params = _no_betting_action(
                step.street, "0", f"{alias}.actionNo", placeholder,
                include_folds=line.strict_postflop and step.street != "preflop",
            )
            conditions.append(gap)
            params.extend(gap_params)
    # The history stops at the decision: nothing is bet on the last step's
    # street between it and the decision, which for an earlier street means
    # nothing at all after it.
    gap, gap_params = _no_betting_action(
        line.steps[-1].street,
        f"{aliases[-1]}.actionNo",
        "A.actionNo",
        placeholder,
        include_folds=line.strict_postflop and line.steps[-1].street != "preflop",
    )
    conditions.append(gap)
    params.extend(gap_params)
    if line.steps[-1].exact_pot_bet:
        # Only the first response to the actual pot bet qualifies. A short
        # all-in call can face a capped price even when the bettor bet pot.
        last = aliases[-1]
        conditions.extend(
            [
                f"A.street = {last}.street",
                f"A.position <> {last}.position",
                "A.actionType IN ('folds', 'calls', 'raises')",
                "(A.actionType = 'folds' OR A.allIn IS FALSE)",
                "A.facingActionType = 'bets'",
                f"A.facingAmount = {last}.potBefore",
                "A.facingSizingBp = 10000",
            ],
        )
        opponent = {"BB": "BTN", "BTN": "BB"}.get(line.steps[-1].position or "")
        if opponent is not None:
            column = _seat_role_column("A") if line.strict_postflop else "A.position"
            conditions.append(f"{column} = {placeholder}")
            params.append(_positions([opponent])[0])
    from_list = ", ".join(f"HandsActions {alias}" for alias in aliases)  # nosec B608  # nosemgrep
    return from_list, conditions, params


def _no_betting_action(
    street: str, low: str, high: str, placeholder: str, *, include_folds: bool = False,
) -> tuple[str, list[Any]]:
    """A condition that no betting action of *street* sits between two numbers.

    Folds before the opener can be ignored. Strict postflop lines also
    exclude folds in gaps so a third player seeing the flop cannot enter
    the heads-up population.
    """
    actions = (*BETTING_ACTIONS, "folds") if include_folds else BETTING_ACTIONS
    marks = ", ".join(placeholder for _ in actions)
    # The street code and the action words are the engine's own constants, and
    # the two bounds are aliases of rows of the same hand: no caller value is
    # interpolated here, and the caller's values are bound in ``params``.
    sql = (
        "NOT EXISTS (SELECT 1 FROM HandsActions G WHERE G.handId = A.handId"  # nosec B608  # nosemgrep
        f" AND G.street = {placeholder} AND G.actionNo > {low} AND G.actionNo < {high}"
        f" AND G.actionType IN ({marks}))"
    )
    return sql, [BOARD_STREET_INDEX[street], *actions]


def _action_line_fragment(value: Any, placeholder: str) -> tuple[list[str], list[Any]]:
    """Named lines as an OR of ordered, correlated matches on prior actions.

    The filter reads the hand's history rather than a summary of it, so a study
    can ask about a line no stored column names. The order bounds are also what
    keeps a line out of the future: an action numbered above the decision cannot
    satisfy them.
    """
    fragments: list[str] = []
    params: list[Any] = []
    for name in (str(item) for item in _as_list(value)):
        from_aliases, conditions, line_params = _line_conditions(resolve_action_line(name), placeholder)
        # The aliases, the street codes and the action words all come from the
        # line table and the engine's own maps; every value the caller supplied
        # is bound in ``params``.
        fragments.append(
            "EXISTS (SELECT 1 FROM " + from_aliases + " WHERE " + " AND ".join(conditions) + ")",  # nosec B608  # nosemgrep
        )
        params.extend(line_params)
    if not fragments:
        return ["1=0"], []
    return ["(" + " OR ".join(fragments) + ")"], params


def _first_on_street_fragment(first: bool) -> tuple[list[str], list[Any]]:
    """Whether an earlier action of the same player exists on the same street."""
    prior = (
        "SELECT 1 FROM HandsActions P WHERE P.handId = A.handId AND P.street = A.street"
        " AND P.playerId = A.playerId AND P.actionNo < A.actionNo"
    )
    return ([f"NOT EXISTS ({prior})"], []) if first else ([f"EXISTS ({prior})"], [])  # nosec B608  # nosemgrep


def _label_fragment(column: str, value: Any, placeholder: str) -> tuple[list[str], list[Any]]:
    """A word present in the situation's JSON list, matched with quotes."""
    fragments: list[str] = []
    params: list[Any] = []
    for label in _as_list(value):
        fragments.append(f"{column} LIKE {placeholder}")
        params.append(_LABEL_PATTERN.format(label))
    if not fragments:
        return ["1=0"], []
    return ["(" + " OR ".join(fragments) + ")"], params


def _identity_pairs(value: Any) -> list[tuple[str, str]]:
    """``(site, alias)`` pairs from a mapping, ``"Site:alias"`` or 2-sequences."""
    if isinstance(value, Mapping):
        return [(str(site), str(alias)) for site, alias in value.items()]
    pairs: list[tuple[str, str]] = []
    for entry in _as_list(value):
        if isinstance(entry, str):
            site, separator, alias = entry.partition(":")
            if not separator or not site.strip() or not alias.strip():
                raise ValueError(f"An identity {entry!r} must read 'Site:alias'")
            pairs.append((site.strip(), alias.strip()))
        elif isinstance(entry, (list, tuple)) and len(entry) == 2:
            pairs.append((str(entry[0]), str(entry[1])))
        else:
            raise ValueError(f"An identity must be a 'Site:alias' or a (site, alias) pair, got {entry!r}")
    return pairs


def _identity_fragment(value: Any, placeholder: str) -> tuple[list[str], list[Any]]:
    """Compile linked identities as parameterized site/name pairs."""
    pairs = _identity_pairs(value)
    if not pairs:
        return ["1=0"], []
    fragments = [f"(S.name = {placeholder} AND P.name = {placeholder})" for _site, _alias in pairs]
    params = [part for pair in pairs for part in pair]
    return ["(" + " OR ".join(fragments) + ")"], params


def _stake_pairs(value: Any) -> list[tuple[str, int | None]]:
    """``(limit type, big blind)`` pairs from ``"nl:2"`` strings or 2-sequences.

    A ``None`` big blind (#1311) is the unknown-stakes selection: the hand text
    stated no blind level, so the pair compiles to an IS NULL predicate.
    """
    pairs: list[tuple[str, int | None]] = []
    for entry in _as_list(value):
        parts = entry.split(":") if isinstance(entry, str) else entry
        if not isinstance(parts, (list, tuple)) or len(parts) != 2:
            raise ValueError(f"A stake must be a 'nl:2' or a (limit type, big blind) pair, got {entry!r}")
        big_blind = parts[1]
        pairs.append((str(parts[0]), None if big_blind is None or big_blind == "None" else int(big_blind)))
    return pairs


def _stake_fragment(value: Any, placeholder: str) -> tuple[list[str], list[Any]]:
    """Compile selected stakes as parameterized limit type/big blind pairs.

    Unknown-stakes pairs (#1311) compile to ``G.bigBlind IS NULL`` -- a
    ``= NULL`` comparison would never match and silently drop those hands.
    """
    pairs = _stake_pairs(value)
    if not pairs:
        return ["1=0"], []
    fragments = []
    params: list[Any] = []
    for limit_type, big_blind in pairs:
        if big_blind is None:
            fragments.append(f"(G.limitType = {placeholder} AND G.bigBlind IS NULL)")
            params.append(limit_type)
        else:
            fragments.append(f"(G.limitType = {placeholder} AND G.bigBlind = {placeholder})")
            params.extend((limit_type, big_blind))
    return ["(" + " OR ".join(fragments) + ")"], params


def _compile_filter(
    name: str,
    value: Any,
    placeholder: str,
    backend: str,
) -> tuple[list[str], list[Any]]:
    """One filter to (SQL fragments, bound parameters)."""
    spec = FILTERS.get(name)
    if spec is None:
        raise ValueError(f"Unknown filter {name!r}; known filters: {sorted(FILTERS)}")
    column = spec.column
    # ``None`` traditionally means "no filter" to callers. Drill-downs need
    # an explicit null predicate, so they use this structured value instead of
    # changing that public convention.
    if isinstance(value, Mapping) and set(value) == {"is_null"}:
        if name == "pair_detail" and value["is_null"]:
            # A NULL pair detail is a real "no pair" classification only when
            # the hand-state join exists. Unknown cards have no HandStates row
            # and must not be pulled into the no-pair bucket (#364).
            return [f"{column} IS NULL", "HS.madeHand IS NOT NULL"], []
        return [f"{column} IS {'NULL' if value['is_null'] else 'NOT NULL'}"], []
    if spec.kind in ("scalar", "set"):
        values = _as_list(value)
        values = spec.coerce(values) if spec.coerce is not None else values
        return _set_fragment(spec.column, values, placeholder)
    if spec.kind in ("range", "range_pct", "range_low", "range_high"):
        return _range_for(spec.kind, column, value, placeholder)
    if spec.kind == "before":
        return [f"{column} < {placeholder}"], [bound_value(value)]
    return _compile_condition_filter(name, spec, value, placeholder, backend)


# The kinds whose value is not a set or a range: booleans, flags, labels and
# identities. Split from the shape dispatch above so neither function has to
# know every kind the other one handles.
_FLAG_KINDS: Final = ("flagset", "flagset_all", "flagset_none")


def _compile_condition_filter(
    name: str,
    spec: _Filter,
    value: Any,
    placeholder: str,
    backend: str,
) -> tuple[list[str], list[Any]]:
    """The condition-shaped filter kinds, not the set or range shapes."""
    column = spec.column
    if spec.kind in ("bool", "hero", "bool_lenient"):
        return _boolean_fragment(column, bool(value), spec.kind in ("hero", "bool_lenient"), backend)
    if spec.kind == "null_check":
        return ([f"{column} IS NOT NULL"] if value else [f"{column} IS NULL"]), []
    if spec.kind in _FLAG_KINDS:
        return _flag_fragment(column, spec.kind, value, spec)
    if spec.kind == "identity_set":
        return _identity_fragment(value, placeholder)
    if spec.kind == "stake_set":
        return _stake_fragment(value, placeholder)
    if spec.kind == "label":
        return _label_fragment(column, value, placeholder)
    if spec.kind == "action_line":
        return _action_line_fragment(value, placeholder)
    if spec.kind in _HAND_EVENT_KINDS:
        return _HAND_EVENT_KINDS[spec.kind](value)
    if spec.kind == "review":
        from fpdb_3_legacy.analytics_review_filters import compile_review_filter

        return compile_review_filter(name, value, placeholder)
    raise ValueError(f"Unknown filter kind for {name!r}: {spec.kind!r}")


def _single_board_fragment(value: Any) -> tuple[list[str], list[Any]]:
    if isinstance(value, str):
        value = {"yes": True, "no": False, "true": True, "false": False}.get(value.strip().lower())
    if not isinstance(value, bool):
        raise ValueError("single_board requires a boolean")
    # A split-board hand may have an ordinary first board.
    condition = (
        "(H.runItTwice IS FALSE"
        " AND NOT EXISTS (SELECT 1 FROM Boards SB WHERE SB.handId = H.id"
        " AND (SB.boardId <> 1 OR SB.boardId IS NULL)))"
    )
    return ([condition if value else f"NOT {condition}"], [])


_HAND_EVENT_KINDS = {
    "first_on_street": _first_on_street_fragment,
    "single_board": _single_board_fragment,
}


def _boolean_fragment(column: str, value: bool, keep_unknown: bool, backend: str) -> tuple[list[str], list[Any]]:
    """A boolean condition, optionally keeping rows the join could not classify.

    ``keep_unknown`` is what makes ``hero: False`` usable for a population: the
    situation join is a ``LEFT JOIN``, and "we do not know this actor" is not
    "this actor is the hero". ``hero: True`` still requires the situation row.
    """
    literal = "1" if backend == "sqlite" else "TRUE"
    if value:
        return [f"{column} = {literal}"], []
    if keep_unknown:
        return [f"({column} IS NULL OR NOT {column} = {literal})"], []
    return [f"(NOT {column} = {literal})"], []


def compile_filters(
    filters: Mapping[str, Any],
    placeholder: str = "%s",
    backend: str = "mysql",
) -> tuple[list[str], list[Any], set[str]]:
    """Translate a filter dict to (conditions, parameters, needed sources)."""
    conditions: list[str] = []
    params: list[Any] = []
    aliases: set[str] = set()
    for name, value in filters.items():
        if value is None:
            continue
        fragments, values = _compile_filter(name, value, placeholder, backend)
        conditions.extend(fragments)
        params.extend(values)
        aliases.update(FILTERS[name].aliases)
    return conditions, params, aliases


def filter_sources(filters: Mapping[str, Any]) -> set[str]:
    """The sources a filter dict reads, for callers planning joins."""
    return {alias for name in filters for alias in FILTERS[name].aliases}


# ---------------------------------------------------------------------------
# Dimensions.
# ---------------------------------------------------------------------------

#: The labels :func:`_blocker_profile_expression` can produce, in precedence
#: order. ``not_classified`` is the absent hand-state row said out loud, never
#: folded into "no blocker".
BLOCKER_PROFILES: Final[tuple[str, ...]] = (
    "nut_flush_blocker",
    "other_blocker",
    "no_blocker",
    "not_classified",
)


def _blocker_profile_expression(alias: str) -> str:
    """How one player's known blockers are grouped for a decision (#1060).

    The stored mask can hold several categories at once, so the grouping states
    one label per decision in a fixed precedence: the nut-flush blocker first --
    the one a river decision is actually about -- then "some other blocker",
    then none.
    """
    nut_flush = BLOCKER_BITS["nut_flush_blocker"]
    return (
        f"CASE WHEN {alias}.madeHand IS NULL THEN 'not_classified' "  # nosec B608  # nosemgrep
        f"WHEN ({alias}.blockersMask & {nut_flush}) <> 0 THEN 'nut_flush_blocker' "
        f"WHEN {alias}.blockersMask = 0 THEN 'no_blocker' "
        "ELSE 'other_blocker' END"
    )

# A dimension is a grouped expression plus the sources it reads. The bucket
# dimensions reuse #296's CASE expression, so a histogram from Python and one
# from the database group by exactly the same boundaries.
DIMENSIONS: Final[dict[str, tuple[str, tuple[str, ...]]]] = {
    "street": ("SI.streetName", ("SI",)),
    "draw_number": (
        _DRAW_NUMBER_CASE,
        ("A", "G"),
    ),
    "cards_drawn": (
        _DRAW_CARDS_DRAWN_CASE,
        ("A", "G"),
    ),
    "position": ("A.position", ("A",)),
    "opponent_position": ("SI.facingPosition", ("SI",)),
    "relative_position": ("A.relativePosition", ("A",)),
    "in_position": ("A.inPosition", ("A",)),
    "stack_bucket": ("SI.stackBucket", ("SI",)),
    "effective_stack_bb": ("A.effectiveStackBB", ("A",)),
    "effective_stack_bucket": (stack_bucket_expression("A."), ("A",)),
    "spr": ("A.sprBefore", ("A",)),
    "spr_bucket": (spr_bucket_expression("A."), ("A",)),
    "bubble_factor_bucket": (bubble_factor_bucket_expression("IB."), ("IB",)),
    "pot_type": ("SI.potType", ("SI",)),
    "role": ("SI.role", ("SI",)),
    "response": ("SI.response", ("SI",)),
    "action_taken": ("A.actionType", ("A",)),
    "action_faced": ("A.facingActionType", ("A",)),
    "all_in": ("A.allIn", ("A",)),
    "multiway": ("SI.multiway", ("SI",)),
    "player": ("P.name", ("P",)),
    "site": ("S.name", ("S",)),
    "game": ("G.category", ("G",)),
    "max_seats": ("G.maxSeats", ("G",)),
    "game_base": ("G.base", ("G",)),
    "limit": ("G.limitType", ("G",)),
    # The big blind of the game a decision was played at, in cents (#1061).
    # The stake filters can only narrow a population; this dimension says what
    # stake the population actually holds, so an export can report variant and
    # stake side by side instead of averaging two stakes into one number.
    "big_blind": ("G.bigBlind", ("G",)),
    # Cash or tournament as one label per decision (#1061), where the
    # ``tournament`` dimension above names the tournament id itself.
    "format": ("CASE WHEN H.tourneyId IS NULL THEN 'cash' ELSE 'tournament' END", ("H",)),
    # The currency a decision was played in (#1062): money figures cannot be
    # pooled across currencies, and a longitudinal window reports which
    # currencies its population actually spans.
    "currency": ("G.currency", ("G",)),
    "tournament": ("H.tourneyId", ("H",)),
    # Codex (#635): the same two groups as the lenient filter, so a drill-down opens the hands
    # it counted: 1 for a knockout, 0 for everything else, an unset flag and cash included.
    "knockout": ("CASE WHEN TT.knockout THEN 1 ELSE 0 END", ("TT",)),
    "session": ("H.sessionId", ("H",)),
    # Qualified with the fact alias: ``facingSizingBp`` exists on the situation
    # table too, so an unqualified reference is ambiguous once it is joined.
    "sizing_bucket": (bucket_case_expression("sizingBp", qualifier="A."), ("A",)),
    "facing_sizing_bucket": (bucket_case_expression("facingSizingBp", qualifier="A."), ("A",)),
    "board_rank": ("BF.rankBucket", ("BF",)),
    "board_suit": ("BF.suitStructure", ("BF",)),
    "board_pairing": ("BF.pairing", ("BF",)),
    "board_connectivity": ("BF.connectivity", ("BF",)),
    "primary_situation": ("SI.primaryLabel", ("SI",)),
    "enum_key": ("SI.enumKey", ("SI",)),
    # The starting-hand class of the acting player's own cards: the 13x13 grid's
    # dimension (#301). It is the class *id* -- the ``StartCards`` primary key,
    # 170 for "cards not known" -- because a label-valued dimension would need
    # 169 SQL branches to agree with ``Card.twoStartCardString``.
    "starting_hand_id": (holdem_class_expression("HP."), ("HP",)),
    # The hand state dimensions (#302): what the acting player held. Grouped
    # straight off the stored columns, so a composition and a drill-down group
    # the same rows the classifier wrote.
    "made_hand": ("HS.madeHand", ("HS",)),
    "made_hand_rank": ("HS.madeHandRank", ("HS",)),
    "pair_detail": ("HS.pairDetail", ("HS",)),
    "nutness": ("HS.nutness", ("HS",)),
    "hand_state_street": ("HS.streetName", ("HS",)),
    # The hand-state blocker profile of the acting player and of the player the
    # decision faces (#1060). Two dimensions rather than one reader: a responder's
    # own cards and the bettor's are different features, and a study says which
    # one it conditions on.
    "blocker_profile": (_blocker_profile_expression("HS"), ("HS",)),
    "facing_blocker_profile": (_blocker_profile_expression("FHS"), ("FHS",)),
    "facing_made_hand": ("COALESCE(FHS.madeHand, 'not_classified')", ("FHS",)),
}


def _dimension(name: str) -> tuple[str, tuple[str, ...]]:
    if name not in DIMENSIONS:
        raise ValueError(f"Unknown group_by dimension {name!r}; known: {sorted(DIMENSIONS)}")
    return DIMENSIONS[name]


_RESERVED_DIMENSION_NAMES: Final[frozenset[str]] = frozenset({"limit", "offset", "order", "group"})


def _alias_of(name: str) -> str:
    """The safe result-column name used for a grouped dimension."""
    return f"{name}_" if name in _RESERVED_DIMENSION_NAMES else name


def _dimension_alias(name: str) -> str:
    """The SQL alias for a grouped dimension."""
    return _alias_of(name)


# ---------------------------------------------------------------------------
# Metrics.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Metric:
    """What a metric computes over the filtered population.

    ``value_sql`` is an aggregate over the fact rows (``None`` means "count the
    rows matching the numerator filters"). ``player_expression`` marks a
    metric whose money is per hand-player: it is summed over the *distinct*
    (handId, playerId) pairs in the filtered population, so three decisions by
    one player do not triple their profit. ``per_opportunity`` divides that
    sum by the decision count, which is what "profit per opportunity" means.

    ``distinct_hands`` marks a frequency whose population is counted in *hands*
    rather than in decisions. The two disagree exactly when a player acts more
    than once in the street being counted -- call a raise preflop and you made
    two decisions but entered one hand -- which is why the classic rates (VPIP,
    PFR) are per hand: counting their decisions would report a player who
    called a raise after limping as two voluntary entries.
    """

    name: str
    unit: str
    value_sql: str | None = None
    frequency: bool = False
    distinct_hands: bool = False
    player_expression: str | None = None
    per_opportunity: bool = False
    ready: bool = True
    #: The tables this metric's own expression reads. A metric that counts
    #: something off ``Hands`` must say so: the join planner only adds the sources
    #: its filters, numerator and dimensions name, and a condition on an alias
    #: nobody joined is invalid SQL rather than a missing join to discover later.
    aliases: tuple[str, ...] = ()


METRICS: Final[dict[str, _Metric]] = {
    "opportunities": _Metric("opportunities", "count", value_sql="COUNT(*)"),
    "average_draw_count": _Metric(
        "average_draw_count",
        "cards",
        value_sql=(
            # The predicate of ``_opportunities_sql``, so the mean and its sample
            # always describe the same decisions, stands pat included.
            f"AVG(CASE WHEN {_DRAW_COUNT_KNOWN_PREDICATE} THEN "
            "CASE WHEN A.actionType = 'stands pat' THEN 0 ELSE A.numDiscarded END "
            "ELSE NULL END)"
        ),
        aliases=("G",),
    ),
    # The population spread of a filtered set (#307): the decision count is the
    # engine's native denominator, but a population is also described by how
    # many hands and how many distinct players those decisions came from. Both
    # are distinct counts, so they must not be read as the row count.
    "hands": _Metric("hands", "count", value_sql="COUNT(DISTINCT A.handId)"),
    "players": _Metric("players", "count", value_sql="COUNT(DISTINCT A.playerId)"),
    # A population is made of sessions as well as players (#1060): two decisions
    # in one session are not two independent observations, and a study that
    # reports an interval has to say how many clusters the sample really has.
    # ``COUNT(DISTINCT ...)`` ignores a hand whose session is unknown, which is
    # the honest reading -- such a hand is not a session we can count.
    "sessions": _Metric("sessions", "count", value_sql="COUNT(DISTINCT H.sessionId)", aliases=("H",)),
    # The window the population actually covers, as opposed to the one a study's
    # date filters asked for. Both are reported: an answer drawn from three hands
    # in a five-year window is a fact about those three hands.
    "window_start": _Metric("window_start", "time", value_sql="MIN(H.startTime)", aliases=("H",)),
    "window_end": _Metric("window_end", "time", value_sql="MAX(H.startTime)", aliases=("H",)),
    "action_count": _Metric("action_count", "count"),
    "frequency": _Metric("frequency", "bp", frequency=True),
    # The per-hand frequency: the same numerator as ``frequency``, but over the
    # hands it happened in rather than over the decisions it happened on. It is
    # what a rate means when a player can act twice in the counted street --
    # VPIP and PFR, the two stats every HUD has shown this way for twenty years.
    "hand_frequency": _Metric("hand_frequency", "bp", frequency=True, distinct_hands=True),
    "average_sizing": _Metric(
        "average_sizing",
        "bp",
        value_sql="AVG(CASE WHEN A.sizingBp > 0 THEN A.sizingBp END)",
    ),
    "average_facing_sizing": _Metric(
        "average_facing_sizing",
        "bp",
        value_sql="AVG(CASE WHEN A.facingSizingBp > 0 THEN A.facingSizingBp END)",
    ),
    "average_spr": _Metric("average_spr", "centi", value_sql="AVG(A.sprBefore)"),
    "average_pot": _Metric("average_pot", "cents", value_sql="AVG(A.potBefore)"),
    "total_profit": _Metric("total_profit", "cents", player_expression="HP.totalProfit"),
    "profit_per_opportunity": _Metric(
        "profit_per_opportunity", "cents", player_expression="HP.totalProfit", per_opportunity=True,
    ),
    "all_in_ev": _Metric("all_in_ev", "cents", player_expression="HP.allInEV"),
    # The rake attributed to the population's hand-player pairs (#1061): the
    # same distinct-pair summing as the profit metrics, so a hand where the
    # population made three decisions contributes its rake once. It is an
    # observed money aggregate, reported only when the caller permits it.
    "total_rake": _Metric("total_rake", "cents", player_expression="HP.rake"),
    "ev_per_opportunity": _Metric(
        "ev_per_opportunity", "cents", player_expression="HP.allInEV", per_opportunity=True,
    ),
}

# Named frequency metrics carry their numerator so the caller does not have to
# restate it. ``frequency`` itself takes the numerator from the query, which is
# how an unanticipated split ("fold to a check-raise by a short stack") stays
# expressible without a new metric.
IMPLIED_NUMERATORS: Final[dict[str, dict[str, Any]]] = {
    "fold_frequency": {"response": "fold"},
    "call_frequency": {"response": "call"},
    "raise_frequency": {"response": ["raise", "complete"]},
    "bet_frequency": {"response": "bet"},
    "check_frequency": {"response": "check"},
    # How often a decision went all-in. The numerator is the act rather than a
    # response token, because a shove can be a bet, a raise or a call and all
    # three are the same event to a tournament player (#369).
    "all_in_frequency": {"all_in": True},
}

KNOWN_METRICS: Final[tuple[str, ...]] = tuple(
    sorted(set(METRICS) | set(IMPLIED_NUMERATORS)),
)


# ---------------------------------------------------------------------------
# The query and its compiled form.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Query:
    """A metric, its filters, the dimensions to group by and a page window.

    ``cutoff`` narrows the population to the hands that started strictly before
    an instant (#985). It is a field rather than a filter because every compiled
    path has to apply it -- the count, the player money, the drill-down ids and
    any contextual split -- and a filter dict can be composed away while a field
    of a frozen query cannot. It is also what makes such a query un-cacheable by
    the incremental aggregate cache, whose deltas are running totals of a
    *moving* bound (see :func:`analytics_cache.is_cacheable`).
    """

    metric: str
    filters: Mapping[str, Any] = field(default_factory=dict)
    numerator: Mapping[str, Any] = field(default_factory=dict)
    group_by: tuple[str, ...] = ()
    limit: int | None = None
    offset: int = 0
    cutoff: Cutoff | None = None

    def resolved(self) -> tuple[_Metric, dict[str, Any], dict[str, Any]]:
        """The metric spec, the filters and the numerator, with implied parts added."""
        if self.metric in IMPLIED_NUMERATORS:
            spec = METRICS["frequency"]
            numerator = {**IMPLIED_NUMERATORS[self.metric], **self.numerator}
        elif self.metric in METRICS:
            spec = METRICS[self.metric]
            numerator = dict(self.numerator)
        else:
            raise ValueError(f"Unknown metric {self.metric!r}; known metrics: {list(KNOWN_METRICS)}")
        return spec, dict(self.filters), numerator


@dataclass(frozen=True)
class CompiledQuery:
    """A compiled query: the SQL, its parameters and a readable description."""

    sql: str
    params: tuple[Any, ...]
    group_by: tuple[str, ...]
    metric: str
    player_sql: str | None = None
    player_params: tuple[Any, ...] = ()
    description: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "metric": self.metric,
            "group_by": list(self.group_by),
            "sql": self.sql,
            "params": list(self.params),
            "player_sql": self.player_sql,
            "player_params": list(self.player_params),
            "description": self.description,
        }


def _describe(
    metric: str,
    filters: Mapping[str, Any],
    numerator: Mapping[str, Any],
    group_by: tuple[str, ...],
    limit: int | None,
    offset: int,
) -> str:
    """A readable rendering of what the query asks, for logs and the browser."""
    lines = [f"metric: {metric}"]
    if filters:
        rendered = ", ".join(f"{name}={value!r}" for name, value in sorted(filters.items()))
        lines.append(f"filters: {rendered}")
    if numerator:
        rendered = ", ".join(f"{name}={value!r}" for name, value in sorted(numerator.items()))
        lines.append(f"numerator: {rendered}")
    lines.append(f"group_by: {', '.join(group_by) if group_by else '(none)'}")
    if limit is not None:
        lines.append(f"page: limit={limit} offset={offset}")
    return "\n".join(lines)


def _describe_cutoff(cutoff: Cutoff) -> str:
    """The population's strict upper bound, spelled out for a reader."""
    return f"cutoff: strictly before {bound_value(cutoff.start_time)} ({cutoff.provenance})"


def _describe_request(
    query: Query,
    filters: Mapping[str, Any],
    numerator: Mapping[str, Any],
) -> str:
    """:func:`_describe` for a whole query, cutoff included.

    A reader of a compiled statement has to see the bound the numbers were taken
    under: "these are the hands before 14:32" and "these are all the hands" read
    the same otherwise, and only one of them is a point-in-time statistic.
    """
    description = _describe(query.metric, filters, numerator, tuple(query.group_by), query.limit, query.offset)
    if query.cutoff is not None:
        description = description + "\n" + _describe_cutoff(query.cutoff)
    return description


def _apply_cutoff(
    query: Query,
    where: list[str],
    where_params: list[Any],
    aliases: set[str],
    placeholder: str,
) -> None:
    """AND the query's strict-before bound onto a compiled WHERE clause.

    Detached from :func:`compile_query` so the count, the drill-down ids and the
    money report apply the identical condition in the identical position: first
    in the WHERE clause, so the parameter order of every compiled statement is
    the same, and added to the alias set so ``H`` is joined even for a query
    whose filters never mention a hand column.
    """
    condition = _cutoff_condition(query, placeholder)
    if condition is None:
        return
    sql, params = condition
    where.insert(0, sql)
    where_params.insert(0, *params)
    aliases.add("H")


def _opportunities_sql(spec: _Metric) -> str:
    if spec.name == "average_draw_count":
        # A mean's denominator is valid draw decisions, not all draw rows.
        return f"SUM(CASE WHEN {_DRAW_COUNT_KNOWN_PREDICATE} THEN 1 ELSE 0 END) AS opportunities"
    if spec.distinct_hands:
        return "COUNT(DISTINCT A.handId) AS opportunities"
    return "COUNT(*) AS opportunities"


def for_database(db: Any, compiled: CompiledQuery) -> CompiledQuery:
    """Keep analytical reads compatible with databases lacking provenance columns."""
    if statistics_eligibility_sql(db) != "1=1":
        return compiled
    return replace(
        compiled,
        sql=compiled.sql.replace(_HAND_ELIGIBILITY, "1=1"),
        player_sql=compiled.player_sql.replace(_HAND_ELIGIBILITY, "1=1") if compiled.player_sql else None,
    )


def compile_query(
    query: Query,
    placeholder: str = "%s",
    backend: str = "mysql",
) -> CompiledQuery:
    """Translate a :class:`Query` into parameterized SQL, nothing executed."""
    if backend not in ("mysql", "postgresql", "sqlite"):
        raise ValueError(f"Unknown backend {backend!r}")
    spec, filters, numerator = query.resolved()

    where, where_params, aliases = compile_filters(filters, placeholder, backend)
    # The numerator's own filters are part of the join graph: ``fold_frequency``
    # counts ``SI.response`` even when the caller's filters never mention the
    # situation table, and a condition on an unjoined alias is invalid SQL.
    numerator_conditions, numerator_params, numerator_aliases = compile_filters(numerator, placeholder, backend)
    # A metric measured off a table of its own (the session count, the sample
    # window) declares it, so the join exists even when no filter names it.
    aliases.update(numerator_aliases | set(spec.aliases))
    for dimension in query.group_by:
        _expression, dimension_aliases = _dimension(dimension)
        aliases.update(dimension_aliases)
    _apply_cutoff(query, where, where_params, aliases, placeholder)
    where.append(_HAND_ELIGIBILITY)

    from_clause = _from_clause(_expand_sources(aliases | {"A", "H"}))

    params: list[Any] = []
    select: list[str] = []
    group_expressions: list[str] = []
    for dimension in query.group_by:
        expression, _ = _dimension(dimension)
        select.append(f"{expression} AS {_dimension_alias(dimension)}")
        group_expressions.append(expression)

    # This stays correct for direct Research queries lacking a known-count filter.
    select.append(_opportunities_sql(spec))

    case_conditions = [f"({condition})" for condition in numerator_conditions]
    case_condition = " AND ".join(case_conditions) if case_conditions else "1=1"
    params.extend(numerator_params)
    if spec.value_sql is not None:
        select.append(f"{spec.value_sql} AS value")
    elif spec.distinct_hands:
        select.append(f"COUNT(DISTINCT CASE WHEN {case_condition} THEN A.handId END) AS actions")
    else:
        select.append(f"SUM(CASE WHEN {case_condition} THEN 1 ELSE 0 END) AS actions")

    sql_parts = ["SELECT\n  " + ",\n  ".join(select), from_clause]
    if where:
        sql_parts.append("WHERE " + " AND ".join(f"({condition})" for condition in where))
    if group_expressions:
        sql_parts.append("GROUP BY " + ", ".join(group_expressions))
        sql_parts.append("ORDER BY " + ", ".join(_dimension_alias(name) for name in query.group_by))
    params.extend(where_params)
    if query.limit is not None:
        sql_parts.append(f"LIMIT {placeholder}")
        params.append(int(query.limit))
        sql_parts.append(f"OFFSET {placeholder}")
        params.append(int(query.offset))
    sql = "\n".join(sql_parts)
    player_sql: str | None = None
    player_params: list[Any] = []
    if spec.player_expression is not None:        # Sum the money over the distinct (handId, playerId) pairs the filters
        # select: a player's hand profit is a property of the hand, not of each
        # decision they made in it.
        inner_group = [f"{_dimension(name)[0]} AS {name}" for name in query.group_by]
        inner_select = ", ".join([*inner_group, "A.handId AS handId", "A.playerId AS playerId"])
        inner_where = " AND ".join(f"({condition})" for condition in where) or "1=1"
        player_columns = [f"P.{name}" for name in query.group_by]
        player_sql = "\n".join(
            [
                "SELECT\n  " + (",\n  ".join(player_columns + [f"SUM(HP.{_player_column(spec)}) AS value"]))
                if player_columns
                else f"SELECT SUM(HP.{_player_column(spec)}) AS value",
                "FROM (",
                f"  SELECT DISTINCT {inner_select}",
                f"  {from_clause}",
                f"  WHERE {inner_where}",
                ") P",
                "JOIN HandsPlayers HP ON HP.handId = P.handId AND HP.playerId = P.playerId",
                ("GROUP BY " + ", ".join(player_columns)) if player_columns else "",
            ],
        )
        player_params.extend(where_params)

    return CompiledQuery(
        sql=escape_literal_percent(sql, placeholder),
        params=tuple(params),
        group_by=tuple(query.group_by),
        metric=query.metric,
        player_sql=escape_literal_percent(player_sql, placeholder) if player_sql is not None else None,
        player_params=tuple(player_params),
        description=_describe_request(query, filters, numerator),
    )


def _player_column(spec: _Metric) -> str:
    """The HandsPlayers column a player-scoped metric sums."""
    if spec.player_expression is None:
        raise ValueError(f"Metric {spec.name!r} has no player expression")
    return spec.player_expression.split(".", 1)[1]


def escape_literal_percent(sql: str, placeholder: str) -> str:
    """Double a literal ``%`` when the driver reads ``%`` as a placeholder.

    psycopg and MySQLdb take pyformat/format parameters, so every ``%`` in a
    statement starts a placeholder unless it is doubled. The Hold'em class
    dimension is written with the modulo operator -- ``(card - 1) % 13`` -- so
    any query grouped by starting hand, which is the range explorer's whole
    purpose, reached psycopg as::

        ProgrammingError: incomplete placeholder: '%'

    SQLite's ``?`` parameters leave ``%`` alone, which is why this only ever
    failed against a real PostgreSQL database and never in the test suite.

    The placeholders the compiler inserted are protected first, so only the
    operators around them are doubled.
    """
    if "%" not in placeholder:
        return sql
    marker = "\x00"
    return sql.replace(placeholder, marker).replace("%", "%%").replace(marker, placeholder)


def compile_hand_ids(
    query: Query,
    placeholder: str = "%s",
    backend: str = "mysql",
    include_numerator: bool = False,
) -> CompiledQuery:
    """The matching hand ids, distinct and ordered -- the drill-down query.

    The hands behind a result row are the *population* the metric was computed
    over (the denominator), not only the hands where the numerator fired: a
    fold frequency is "these hands, of which N folds". Pass
    ``include_numerator=True`` to narrow to the numerator.
    """
    _spec, filters, numerator = query.resolved()
    if include_numerator:
        filter_where, filter_params, filter_aliases = compile_filters(filters, placeholder, backend)
        numerator_where, numerator_params, numerator_aliases = compile_filters(numerator, placeholder, backend)
        where = [*filter_where, *numerator_where]
        where_params = [*filter_params, *numerator_params]
        aliases = filter_aliases | numerator_aliases
        combined = {**filters, **numerator}
    else:
        combined = dict(filters)
        where, where_params, aliases = compile_filters(combined, placeholder, backend)
    # The drill-down has to open exactly the hands the metric counted, so the
    # bound is applied here too: an id from behind the cutoff would open a hand
    # the replayed frame could not have seen yet (#985). The metric's own sources
    # are joined for the same reason: a count measured off ``Hands`` cannot be
    # drilled into through a query that never joins it.
    aliases.update(_spec.aliases)
    _apply_cutoff(query, where, where_params, aliases, placeholder)
    where.append(_HAND_ELIGIBILITY)
    needed = _expand_sources(aliases | {"A", "H"})
    sql_parts = [
        "SELECT DISTINCT A.handId AS handId",
        _from_clause(needed),
    ]
    if where:
        sql_parts.append("WHERE " + " AND ".join(f"({condition})" for condition in where))
    sql_parts.append("ORDER BY A.handId")
    params = list(where_params)
    if query.limit is not None:
        sql_parts.append(f"LIMIT {placeholder}")
        params.append(int(query.limit))
        sql_parts.append(f"OFFSET {placeholder}")
        params.append(int(query.offset))
    return CompiledQuery(
        sql=escape_literal_percent("\n".join(sql_parts), placeholder),
        params=tuple(params),
        group_by=(),
        metric=f"{query.metric} (hand ids)",
        description=_describe(
            f"{query.metric} (hand ids)",
            combined,
            {},
            (),
            query.limit,
            query.offset,
        )
        + ("\n" + _describe_cutoff(query.cutoff) if query.cutoff is not None else ""),
    )


def compile_decision_ids(
    query: Query,
    placeholder: str = "%s",
    backend: str = "mysql",
) -> CompiledQuery:
    """Compile the exact action decisions that match a Research population.

    Unlike :func:`compile_hand_ids`, this query retains player and ActionNo so
    a Research consumer can select decisions without discarding the rest of a
    hand's history when it later reconstructs context.
    """
    if backend not in ("mysql", "postgresql", "sqlite"):
        raise ValueError(f"Unknown backend {backend!r}")
    spec, filters, _numerator = query.resolved()
    where, params, aliases = compile_filters(filters, placeholder, backend)
    aliases.update(set(spec.aliases) | {"P"})
    _apply_cutoff(query, where, params, aliases, placeholder)
    where.append(_HAND_ELIGIBILITY)
    needed = _expand_sources(aliases | {"A", "H"})
    sql_parts = [
        "SELECT DISTINCT A.handId AS handId, P.name AS playerName, A.actionNo AS actionNo",
        _from_clause(needed),
    ]
    if where:
        sql_parts.append("WHERE " + " AND ".join(f"({condition})" for condition in where))
    sql_parts.append("ORDER BY handId, playerName, actionNo")
    query_params = list(params)
    if query.limit is not None:
        sql_parts.append(f"LIMIT {placeholder}")
        query_params.append(int(query.limit))
        sql_parts.append(f"OFFSET {placeholder}")
        query_params.append(int(query.offset))
    return CompiledQuery(
        sql=escape_literal_percent("\n".join(sql_parts), placeholder),
        params=tuple(query_params),
        group_by=(),
        metric=f"{query.metric} (decision ids)",
        description=_describe(
            f"{query.metric} (decision ids)", filters, {}, (), query.limit, query.offset
        ) + ("\n" + _describe_cutoff(query.cutoff) if query.cutoff is not None else ""),
    )


# ---------------------------------------------------------------------------
# Execution.
# ---------------------------------------------------------------------------


@dataclass
class QueryRow:
    """One grouped result: the numerator, the denominator and the metric."""

    group: dict[str, Any]
    opportunities: int
    actions: int
    value: float | None
    unit: str
    frequency_bp: int | None = None
    frequency_reason: str | None = None

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = dict(self.group)
        out["opportunities"] = self.opportunities
        out["actions"] = self.actions
        out["value"] = self.value
        out["unit"] = self.unit
        if self.frequency_bp is not None:
            out["frequency_bp"] = self.frequency_bp
        if self.frequency_reason is not None:
            out["frequency_reason"] = self.frequency_reason
        if self.frequency_reason == "missing_denominator":
            out["opportunities"] = None
        if self.frequency_reason == "missing_numerator":
            out["actions"] = None
        return out


@dataclass
class QueryResult:
    """A query's rows, plus the statement and description that produced them."""

    rows: list[QueryRow]
    compiled: CompiledQuery

    def as_dicts(self) -> list[dict[str, Any]]:
        return [row.as_dict() for row in self.rows]

    @property
    def total_opportunities(self) -> int:
        return sum(row.opportunities for row in self.rows)

    @property
    def total_actions(self) -> int:
        return sum(row.actions for row in self.rows)


def _backend_name(db: Any) -> str:
    """The Database backend constant as the compiler's name."""
    backend = getattr(db, "backend", None)
    names: dict[int, str] = {2: "mysql", 3: "postgresql", 4: "sqlite"}
    return names[backend] if isinstance(backend, int) and backend in names else "mysql"


def _placeholder(db: Any) -> str:
    try:
        return str(db.sql.query["placeholder"])
    except (AttributeError, KeyError):
        return "%s"


def binary_frequency(actions: int | None, opportunities: int | None) -> tuple[int | None, str | None]:
    """Return basis points and an unavailable reason for a binary rate."""
    if opportunities is None:
        return None, "missing_denominator"
    if actions is None:
        return None, "missing_numerator"
    if actions < 0 or opportunities < 0 or actions > opportunities:
        raise ValueError("Invalid binary frequency counts")
    if opportunities == 0:
        return None, "no_opportunity"
    return actions * 10000 // opportunities, None


def run_query(db: Any, query: Query) -> QueryResult:
    """Compile and execute a query against a Database, merging player money."""
    backend = _backend_name(db)
    placeholder = _placeholder(db)
    compiled = for_database(db, compile_query(query, placeholder, backend))
    cursor = db.get_cursor()
    cursor.execute(compiled.sql, compiled.params)  # nosec B608  # nosemgrep
    columns = [description[0] for description in cursor.description]
    rows = [dict(zip(columns, raw)) for raw in cursor.fetchall()]

    player_totals: dict[tuple[Any, ...], float] = {}
    if compiled.player_sql is not None:
        cursor.execute(compiled.player_sql, compiled.player_params)  # nosec B608  # nosemgrep
        player_columns = [description[0] for description in cursor.description]
        for raw in cursor.fetchall():
            row = dict(zip(player_columns, raw))
            key = tuple(row[_alias_of(name)] for name in query.group_by)
            player_totals[key] = float(row["value"] or 0)

    spec, _filters, _numerator = query.resolved()
    result_rows: list[QueryRow] = []
    for row in rows:
        key = tuple(row[_alias_of(name)] for name in query.group_by)
        group = {name: row[_alias_of(name)] for name in query.group_by}
        opportunities = int(row["opportunities"] or 0)
        actions = int(row.get("actions") or 0)
        value: float | None
        if spec.player_expression is not None:
            total = player_totals.get(key, 0.0)
            value = round(total / opportunities, 4) if spec.per_opportunity and opportunities else total
        elif spec.frequency:
            value = actions
        elif spec.value_sql is None:
            value = actions
        else:
            value = row.get("value")
        frequency_bp = frequency_reason = None
        if spec.frequency:
            raw_actions = row.get("actions")
            raw_opportunities = row.get("opportunities")
            # SUM over an empty population may be NULL while COUNT is zero.
            if raw_actions is None and raw_opportunities == 0:
                raw_actions = 0
            frequency_bp, frequency_reason = binary_frequency(
                int(raw_actions) if raw_actions is not None else None,
                int(raw_opportunities) if raw_opportunities is not None else None,
            )
            if frequency_reason is not None:
                value = None
        result_rows.append(
            QueryRow(
                group=group,
                opportunities=opportunities,
                actions=actions,
                value=value,
                unit=spec.unit,
                frequency_bp=frequency_bp,
                frequency_reason=frequency_reason,
            ),
        )
    return QueryResult(rows=result_rows, compiled=compiled)


def run_hand_ids(db: Any, query: Query, include_numerator: bool = False) -> list[int]:
    """The matching hand ids, the drill-down entry point of a result row."""
    compiled = for_database(db, compile_hand_ids(query, _placeholder(db), _backend_name(db), include_numerator))
    cursor = db.get_cursor()
    cursor.execute(compiled.sql, compiled.params)
    return [int(row[0]) for row in cursor.fetchall()]


def run_decision_ids(db: Any, query: Query) -> list[tuple[int, str, int]]:
    """Return unique `(handId, playerName, actionNo)` rows matching filters."""
    compiled = for_database(db, compile_decision_ids(query, _placeholder(db), _backend_name(db)))
    cursor = db.get_cursor()
    cursor.execute(compiled.sql, compiled.params)
    return [(int(hand_id), str(player_name), int(action_no)) for hand_id, player_name, action_no in cursor.fetchall()]


__all__ = [
    "BASE_ALIAS",
    "BLOCKER_PROFILES",
    "DIMENSIONS",
    "FILTERS",
    "IMPLIED_NUMERATORS",
    "KNOWN_METRICS",
    "METRICS",
    "POSITION_CODES",
    "PROVENANCE_START_TIME",
    "SOURCES",
    "CompiledQuery",
    "Cutoff",
    "Query",
    "QueryResult",
    "QueryRow",
    "bound_value",
    "compile_filters",
    "compile_decision_ids",
    "compile_hand_ids",
    "cutoff_condition",
    "escape_literal_percent",
    "compile_query",
    "filter_sources",
    "run_hand_ids",
    "run_decision_ids",
    "run_query",
]
