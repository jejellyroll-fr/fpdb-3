"""The hand-built database of the point-in-time HUD tests (#985).

One small database rather than an imported corpus, because the cases that matter
are exactly the ones an import makes hard to aim at: a hand played earlier but
imported later, two hands sharing a timestamp, a target hand and its neighbours
on the same day, the same alias on two rooms, two currencies on one room, a cash
game and a tournament, two stakes, a three-handed table. Each row is written with
a fixed statement from :data:`STATEMENTS` and its values.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

# -- the fixture -------------------------------------------------------------

WINAMAX = "Winamax"
POKERSTARS = "PokerStars"

HERO = 1
VILLAIN = 2
HERO_ELSEWHERE = 3

#: NL100 EUR on Winamax: the game the replayed hand was dealt at.
NL100_EUR = 10
#: NL200 EUR on Winamax: the same game at another stake, which the default
#: profile's comparable-blind band includes and a strict one does not.
NL200_EUR = 11
#: NL100 in dollars on the same room: a total over two currencies is not a total.
NL100_USD = 12
#: A tournament, so cash and tour populations cannot mix.
TOURNAMENT = 13
#: NL100 on another room, for the alias that exists on both.
NL100_ELSEWHERE = 14

#: The replayed hand: its start time is the cutoff of every population below.
TARGET_HAND = 2
CUTOFF = datetime(2026, 5, 1, 12, 0, 0)

#: ``(hand id, gametype, startTime, seats, tourneyId, importTime)``, in *import*
#: order: hand 4 was played first and imported last, hand 5 ties with the target.
HANDS: tuple[tuple[int, int, str, int, int | None, str], ...] = (
    (1, NL100_EUR, "2026-05-01 10:00:00", 6, None, "2026-05-01 10:05:00"),
    (TARGET_HAND, NL100_EUR, "2026-05-01 12:00:00", 6, None, "2026-05-01 12:05:00"),
    (3, NL100_EUR, "2026-05-01 14:00:00", 6, None, "2026-05-01 14:05:00"),
    (4, NL100_EUR, "2026-05-01 09:00:00", 6, None, "2026-05-01 18:00:00"),
    (5, NL100_EUR, "2026-05-01 12:00:00", 6, None, "2026-05-01 12:10:00"),
    (6, NL200_EUR, "2026-05-01 11:00:00", 6, None, "2026-05-01 11:05:00"),
    (7, NL100_USD, "2026-05-01 11:30:00", 6, None, "2026-05-01 11:35:00"),
    (8, TOURNAMENT, "2026-05-01 11:45:00", 9, 1, "2026-05-01 11:50:00"),
    # 25 hours before the cutoff: outside a session window, inside all history.
    (9, NL100_EUR, "2026-04-30 11:00:00", 6, None, "2026-04-30 11:05:00"),
    # A three-handed table, for the profile's table-size band.
    (10, NL100_EUR, "2026-05-01 10:30:00", 3, None, "2026-05-01 10:35:00"),
    # Another room, played by the same alias as the hero.
    (11, NL100_ELSEWHERE, "2026-05-01 10:15:00", 6, None, "2026-05-01 10:20:00"),
    # Late the previous evening: in the poker day of a 06:00 day start only.
    (12, NL100_EUR, "2026-04-30 20:00:00", 6, None, "2026-04-30 20:05:00"),
)

#: ``(hand id, player id, seat, startCash, committed, winnings, totalProfit)``.
#: The hero plays everything that is his; the villain only hand 1 and hand 3.
HAND_PLAYERS: tuple[tuple[int, int, int, int, int, int, int], ...] = (
    (1, HERO, 1, 10000, 500, 1500, 1000),
    (1, VILLAIN, 2, 10000, 500, 0, -500),
    (TARGET_HAND, HERO, 1, 10000, 300, 0, -300),
    (TARGET_HAND, VILLAIN, 2, 10000, 300, 900, 600),
    (3, HERO, 1, 12000, 700, 0, -700),
    (3, VILLAIN, 2, 12000, 700, 2100, 1400),
    (4, HERO, 1, 9000, 200, 600, 400),
    (5, HERO, 1, 9500, 250, 0, -250),
    (6, HERO, 1, 20000, 800, 2400, 1600),
    (7, HERO, 1, 10000, 100, 0, -100),
    (8, HERO, 1, 3000, 0, 0, 0),
    (9, HERO, 1, 10000, 400, 1200, 800),
    (10, HERO, 1, 10000, 100, 300, 200),
    (11, HERO_ELSEWHERE, 1, 10000, 600, 1800, 1200),
    (12, HERO, 1, 10000, 350, 0, -350),
)

#: ``(hand id, player id, street0VPI, vpi chance, aggr, aggr chance)``: the
#: preflop flags the manual family aggregates, the same columns HudCache rolls up.
PREFLOP_FLAGS: tuple[tuple[int, int, int, int, int, int], ...] = (
    (1, HERO, 1, 1, 1, 1),
    (1, VILLAIN, 1, 1, 0, 1),
    (TARGET_HAND, HERO, 1, 1, 0, 1),
    (TARGET_HAND, VILLAIN, 0, 0, 0, 0),
    (3, HERO, 1, 1, 1, 1),
    (4, HERO, 0, 1, 0, 1),
    (5, HERO, 1, 1, 1, 1),
    (6, HERO, 1, 1, 0, 1),
    (7, HERO, 1, 1, 1, 1),
    (9, HERO, 1, 1, 1, 1),
    (10, HERO, 1, 1, 0, 1),
    (11, HERO_ELSEWHERE, 1, 1, 1, 1),
    (12, HERO, 1, 1, 1, 1),
)

#: One preflop decision facing a 3-bet per hand, for the hero's pre-cutoff hands.
#: ``(hand id, player id, response)``: two folds and a call, so the definition's
#: own rate is 2/3 and the manual family's ``fold_to_cbet_flop`` is a 0/1 sample.
DECISIONS: tuple[tuple[int, int, str], ...] = (
    (1, HERO, "fold"),
    (4, HERO, "fold"),
    (9, HERO, "call"),
)

# Codacy refuses SQL string building in tests: one row per statement, values bound.
STATEMENTS: Mapping[str, str] = {
    "site": "INSERT INTO Sites (name, code) VALUES (?, ?)",
    "site_lookup": "SELECT id FROM Sites WHERE name = ?",
    "player": "INSERT INTO Players (id, name, siteId, hero) VALUES (?, ?, ?, 0)",
    "gametype": (
        "INSERT INTO Gametypes (id, siteId, currency, type, base, category, limitType, hiLo,"
        " mix, smallBlind, bigBlind, smallBet, bigBet, maxSeats, ante, buyinType, fast,"
        " newToGame, homeGame, split)"
        " VALUES (?, ?, ?, ?, 'hold', 'holdem', 'nl', 'h', 'none', 50, ?, 50, 100, ?, 0,"
        " 'regular', 0, 0, 0, 0)"
    ),
    "hand": (
        "INSERT INTO Hands (id, tableName, siteHandNo, gametypeId, tourneyId, fileId, startTime,"
        " importTime, seats, heroSeat, maxPosition, playersVpi, playersAtStreet1,"
        " playersAtStreet2, playersAtStreet3, playersAtStreet4, playersAtShowdown,"
        " street0Raises, street1Raises, street2Raises, street3Raises, street4Raises)"
        " VALUES (:hand, 'Table', :hand, :gametype, :tourney, 1, :start_time, :import_time,"
        " :seats, 1, :seats, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)"
    ),
    "hand_player": (
        "INSERT INTO HandsPlayers (handId, playerId, seatNo, sitout, startCash, effStack,"
        " committed, winnings, rake, rakeDealt, rakeContributed, rakeWeighted, totalProfit,"
        " allInEV, card1, card2, common, street0VPI, street0VPIChance, street0Aggr,"
        " street0AggrChance, street1Seen, sawShowdown, wonAtSD, street1CBDone,"
        " street1CBChance, foldToStreet1CBDone, foldToStreet1CBChance)"
        " VALUES (:hand, :player, :seat, 0, :start_cash, :start_cash, :committed, :winnings,"
        " 0, 0, 0, 0, :profit, :profit, 0, 0, 0, 0, 0, 0, 0, 1, 1, 0, 0, 0, 0, 1)"
    ),
    "faced_cbet_fold": (
        "UPDATE HandsPlayers SET foldToStreet1CBDone = 1 WHERE handId = ? AND playerId = ?"
    ),
    "facing_cbet": (
        "INSERT INTO HandsSituations (handId, playerId, actionNo, street, streetName, labels,"
        " response, isHero) VALUES (?, ?, ?, 1, 'flop', '[\"facing_cbet\"]', ?, 1)"
    ),
    "preflop_flags": (
        "UPDATE HandsPlayers SET street0VPI = ?, street0VPIChance = ?, street0Aggr = ?,"
        " street0AggrChance = ? WHERE handId = ? AND playerId = ?"
    ),
    "action": (
        "INSERT INTO HandsActions (handId, playerId, street, actionNo, streetActionNo, actionId,"
        " actionType, allIn)"
        " VALUES (?, ?, 0, ?, ?, 3, 'folds', 0)"
    ),
    "situation": (
        "INSERT INTO HandsSituations (handId, playerId, actionNo, street, streetName, labels,"
        " response, isHero)"
        " VALUES (?, ?, ?, 0, 'preflop', '[\"facing_3bet\"]', ?, 1)"
    ),
    "reference_hands": (
        "SELECT COUNT(*) FROM HandsPlayers hp"
        " JOIN Hands h ON h.id = hp.handId"
        " JOIN Gametypes g ON g.id = h.gametypeId"
        " WHERE hp.playerId = ? AND h.startTime < ? AND h.id <> ? AND g.type = 'ring'"
        " AND g.category = 'holdem' AND g.limitType = 'nl' AND g.currency = 'EUR'"
    ),
    "reference_profit": (
        "SELECT COALESCE(SUM(hp.totalProfit), 0) FROM HandsPlayers hp"
        " JOIN Hands h ON h.id = hp.handId"
        " JOIN Gametypes g ON g.id = h.gametypeId"
        " WHERE hp.playerId = ? AND h.startTime < ? AND h.id <> ? AND g.type = 'ring'"
        " AND g.category = 'holdem' AND g.limitType = 'nl' AND g.currency = 'EUR'"
    ),
    "reference_vpip_chance": (
        "SELECT COALESCE(SUM(hp.street0VPIChance), 0) FROM HandsPlayers hp"
        " JOIN Hands h ON h.id = hp.handId"
        " JOIN Gametypes g ON g.id = h.gametypeId"
        " WHERE hp.playerId = ? AND h.startTime < ? AND h.id <> ? AND g.type = 'ring'"
        " AND g.category = 'holdem' AND g.limitType = 'nl' AND g.currency = 'EUR'"
    ),
    "mark_stale": "UPDATE AnalyticsMeta SET value = '0' WHERE name = ?",
}


def insert_hand(
    cursor: Any,
    hand_id: int,
    gametype_id: int,
    start_time: str,
    seats: int,
    tourney_id: int | None,
    import_time: str,
) -> None:
    """Write one hand row, with only the values a test cares about."""
    cursor.execute(
        STATEMENTS["hand"],
        {
            "hand": hand_id,
            "gametype": gametype_id,
            "tourney": tourney_id,
            "start_time": start_time,
            "import_time": import_time,
            "seats": seats,
        },
    )


def insert_hand_player(
    cursor: Any,
    hand_id: int,
    player_id: int,
    seat: int,
    start_cash: int,
    committed: int,
    winnings: int,
    profit: int,
) -> None:
    """Write one hand-player row: the seat, its money and its result."""
    cursor.execute(
        STATEMENTS["hand_player"],
        {
            "hand": hand_id,
            "player": player_id,
            "seat": seat,
            "start_cash": start_cash,
            "committed": committed,
            "winnings": winnings,
            "profit": profit,
        },
    )


def _site_row_id(cursor: Any, name: str) -> int:
    """The id of a shipped room, added when the configuration does not list it."""
    cursor.execute(STATEMENTS["site_lookup"], (name,))
    found = cursor.fetchone()
    if found is not None:
        return int(found[0])
    cursor.execute(STATEMENTS["site"], (name, name[:1]))
    return int(cursor.lastrowid)


def seed(db: Any) -> None:
    """Write the whole fixture database."""
    cursor = db.get_cursor()
    # ``recreate_tables`` has already seeded the shipped rooms, so the fixture
    # binds to their ids rather than inventing its own.
    winamax = _site_row_id(cursor, WINAMAX)
    pokerstars = _site_row_id(cursor, POKERSTARS)
    cursor.execute(STATEMENTS["player"], (HERO, "Hero", winamax))
    cursor.execute(STATEMENTS["player"], (VILLAIN, "Villain", winamax))
    cursor.execute(STATEMENTS["player"], (HERO_ELSEWHERE, "Hero", pokerstars))
    for gametype_id, site_id, currency, kind, big_blind, max_seats in (
        (NL100_EUR, winamax, "EUR", "ring", 100, 6),
        (NL200_EUR, winamax, "EUR", "ring", 200, 6),
        (NL100_USD, winamax, "USD", "ring", 100, 6),
        (TOURNAMENT, winamax, "EUR", "tour", 20, 9),
        (NL100_ELSEWHERE, pokerstars, "USD", "ring", 100, 6),
    ):
        cursor.execute(
            STATEMENTS["gametype"],
            (gametype_id, site_id, currency, kind, big_blind, max_seats),
        )
    for hand_id, gametype_id, start_time, seats, tourney_id, import_time in HANDS:
        insert_hand(cursor, hand_id, gametype_id, start_time, seats, tourney_id, import_time)
    for hand_id, player_id, seat, start_cash, committed, winnings, profit in HAND_PLAYERS:
        insert_hand_player(cursor, hand_id, player_id, seat, start_cash, committed, winnings, profit)
    for hand_id, player_id, vpip, chance, aggr, aggr_chance in PREFLOP_FLAGS:
        cursor.execute(
            STATEMENTS["preflop_flags"],
            (vpip, chance, aggr, aggr_chance, hand_id, player_id),
        )
    for action_no, (hand_id, player_id, response) in enumerate(DECISIONS, start=1):
        cursor.execute(STATEMENTS["action"], (hand_id, player_id, action_no, action_no))
        cursor.execute(STATEMENTS["situation"], (hand_id, player_id, action_no, response))
    db.commit()
