"""Read-only comparison of a supplied parsed NLHE hand with saved source rows.

Matching rows do not prove that the supplied source itself is complete.
The caller must establish that separately before planning a repair.
"""

from contextlib import closing
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from fpdb_3_legacy.DerivedStats import DerivedStats


@dataclass(frozen=True)
class SourceComparison:
    matched: bool
    reason: str
    action_no: int | None = None


def _query(db: Any, sql: str, params: tuple = ()):
    placeholder = db.sql.query["placeholder"]
    if placeholder not in {"?", "%s"}:
        raise ValueError("Unsupported database placeholder")
    with closing(db.get_cursor()) as cursor:
        cursor.execute(sql.replace("?", placeholder), params)  # nosemgrep
        return cursor.fetchall()


def _source_players(hand: Any) -> set[str] | None:
    seats = getattr(hand, "_source_seats", ())
    verified = getattr(hand, "_verified_source_seats", {})
    if not seats or not verified or any(not isinstance(seat, int) or isinstance(seat, bool) or seat <= 0
                                       for seat in verified.values()):
        return None
    if len(set(verified.values())) != len(verified):
        return None
    names = [str(player[1]) for player in hand.players]
    if len(set(names)) != len(names) or any(verified.get(str(player[1])) != player[0] for player in hand.players):
        return None
    return set(names)


def _cents(value: Any) -> int | None:
    try:
        amount = Decimal(str(value))
        cents = amount * 100
        return int(cents) if cents.is_finite() and cents >= 0 and cents == cents.to_integral_value() else None
    except (InvalidOperation, ValueError, TypeError):
        return None


def _same_game(game: dict, saved: tuple) -> bool:
    game_type, base, category, limit, small_blind, big_blind, currency = saved
    return (
        (game_type, base, category, limit, currency) == (
            game.get("type"), game.get("base"), game.get("category"), game.get("limitType"), game.get("currency")
        )
        and _cents(game.get("sb")) is not None and _cents(game.get("bb")) is not None
        and (small_blind, big_blind) == (_cents(game["sb"]), _cents(game["bb"]))
    )


def _identity_problem(identity: list, hand: Any, game: dict) -> str | None:
    if len(identity) != 1 or str(identity[0][0]) != str(hand.handid) or identity[0][1] != hand.sitename:
        return "hand_identity_mismatch"
    if not _same_game(game, identity[0][3:]):
        return "game_identity_mismatch"
    return None


def compare_saved_nlhe_source(db: Any, hand_id: int, hand: Any) -> SourceComparison:
    """Compare site identity, players and ordered action facts without writes.

    The supplied hand must be parsed from an independently verified original
    history. The caller must provide a stable database snapshot for the reads.
    Diagnostics contain no player names or hand-history text.
    """
    game = getattr(hand, "gametype", None)
    if not isinstance(game, dict) or (game.get("base"), game.get("category"), game.get("limitType")) != (
        "hold", "holdem", "nl"
    ):
        return SourceComparison(False, "unsupported_betting_structure")
    names = _source_players(hand)
    if not names:
        return SourceComparison(False, "unverified_source_seats")
    identity = _query(db, """
        SELECT h.siteHandNo, s.name, g.siteId, g.type, g.base, g.category, g.limitType,
               g.smallBlind, g.bigBlind, g.currency FROM Hands h
        JOIN Gametypes g ON g.id = h.gametypeId JOIN Sites s ON s.id = g.siteId
        WHERE h.id = ?
    """, (hand_id,))
    problem = _identity_problem(identity, hand, game)
    if problem:
        return SourceComparison(False, problem)
    site_id = identity[0][2]
    players = _query(db, """
        SELECT hp.playerId, p.name, p.siteId, hp.seatNo, hp.startCash FROM HandsPlayers hp
        JOIN Players p ON p.id = hp.playerId WHERE hp.handId = ?
    """, (hand_id,))
    if len(players) != len(names) or {row[1] for row in players} != names or any(row[2] != site_id for row in players):
        return SourceComparison(False, "player_identity_mismatch")
    expected_players = {str(player[1]): (player[0], _cents(player[2])) for player in hand.players}
    if any((row[3], row[4]) != expected_players[row[1]] for row in players):
        return SourceComparison(False, "seat_or_stack_mismatch")
    player_names = {row[0]: row[1] for row in players}
    return _compare_actions(db, hand_id, hand, names, player_names)


def _action_problem(row: tuple, expected: dict | None, player_names: dict) -> str | None:
    _, street, index, player_id, action_id, amount, raise_to, called, all_in = row
    if expected is None:
        return "action_number_mismatch"
    if action_id is None or all_in not in (False, True):
        return "incomplete_saved_action"
    actual = (street, index, player_names.get(player_id), action_id, amount, raise_to, called, bool(all_in))
    wanted = tuple(expected[key] for key in (
        "street", "streetActionNo", "player", "actionId", "amount", "raiseTo", "amountCalled", "allIn"
    ))
    return "action_mismatch" if actual != wanted else None


def _compare_actions(db: Any, hand_id: int, hand: Any, names: set[str], player_names: dict) -> SourceComparison:
    stats = DerivedStats()
    stats.handsplayers = {name: {} for name in names}
    stats.assembleHandsActions(hand)
    if not stats.handsactions:
        return SourceComparison(False, "missing_source_actions")
    saved = _query(db, """
        SELECT actionNo, street, streetActionNo, playerId, actionId, amount, raiseTo, amountCalled, allIn
        FROM HandsActions WHERE handId = ? ORDER BY actionNo
    """, (hand_id,))
    if len(saved) != len(stats.handsactions):
        return SourceComparison(False, "action_count_mismatch")
    if [row[0] for row in saved] != list(range(1, len(saved) + 1)):
        return SourceComparison(False, "action_number_mismatch")
    for row in saved:
        number = row[0]
        problem = _action_problem(row, stats.handsactions.get(number), player_names)
        if problem:
            return SourceComparison(False, problem, number)
    return SourceComparison(True, "saved_source_matches")
