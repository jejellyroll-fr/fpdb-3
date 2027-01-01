"""Independently labelled RFI decisions through SQL, caches and HUD (#1456).

The two pinned repository histories are synthetic controls, not evidence of
native room rules. RFI means a legal raise in an unopened pot. The first
raise closes the opportunity for every subsequent actor in these hands.
"""

from hashlib import sha256
from pathlib import Path

import pytest

from fpdb_3_legacy.stats_preflop import rfi_total
from tools.corpus.wave2_reconciliation import (
    DecisionKey,
    Evidence,
    State,
    compare_hand_flags,
    project_cache_counts,
    project_hand_flags,
    read_cache_counts,
    read_hand_flags,
)

ROOT = Path(__file__).resolve().parents[1]

# Actor order starts after the big blind. Source actions 1 and 2 are posts.
# Labels were transcribed from the text before invoking the importer.
PILOTS = (
    ("holdem", "tests/fixtures/hands/pokerstars/holdem/cash_nl_6max.txt",
     "e7d0eda5cd161e8ff1618de3abb6fb4f10e78837836c1184133e0ad1dc80af70",
     "1234567890", "NLHE", (4, 5, 6, 1, 2, 3), ("folds", "folds", "folds", "raises", "calls", "folds")),
    ("plo4", "tests/fixtures/analytics/plo_river/01_plo4_river_two_barrels_bb_folds.txt",
     "f974bd1679cb2159eafd702b587c481d45b6f85283efb873f31e0e67eaa4bcf1",
     "3400000001", "PLO4", (6, 1, 2, 3, 4, 5), ("folds", "folds", "folds", "raises", "folds", "calls")),
)


@pytest.mark.parametrize("pilot", PILOTS, ids=lambda p: p[0])
@pytest.mark.parametrize("attempt", (1, 2), ids=("first-import", "independent-reimport"))
def test_rfi_consumers(pilot, attempt, importer, fresh_db, legacy_config, record_property):
    _name, path, digest, site_hand, variant, seats, actions = pilot
    source = ROOT / path
    assert sha256(source.read_bytes().replace(b"\r\n", b"\n")).hexdigest() == digest
    record_property("import_attempt", attempt)
    record_property("backend", "SQLite")
    record_property("PostgreSQL", "untested")
    record_property("MySQL", "untested")
    settings = legacy_config.get_import_parameters()
    settings["cacheSessions"] = True
    legacy_config.get_import_parameters = lambda: settings
    # These pinned synthetic histories have an explicitly declared source.
    from tests.helpers.declared_history import add_declared_fixture

    assert add_declared_fixture(importer, source, "PokerStars", "PokerStars.COM")
    assert importer.runImport()[0] == 1
    expected = [
        Evidence(DecisionKey("PokerStars", site_hand, variant, seat, "preflop", number, "rfi", "1"),
                 {"state": State.ELIGIBLE if number <= 6 else State.EXCLUDED, "done": number == 6})
        for number, seat in enumerate(seats, 3)
    ]
    expected_flags = project_hand_flags(expected)
    cursor = fresh_db.get_cursor()
    actual_flags = read_hand_flags(cursor, hands=(site_hand,), room="PokerStars",
                                   site_name="PokerStars.COM", variant=variant,
                                   statistics=("rfi",), rule_version="1")
    assert compare_hand_flags(expected_flags, actual_flags) == []
    cursor.execute(
        "SELECT h.id, hp.seatNo, hp.playerId, h.gametypeId, hp.position "
        "FROM Hands h JOIN HandsPlayers hp ON hp.handId=h.id WHERE h.siteHandNo=?",
        (site_hand,),
    )
    rows = cursor.fetchall()
    assert len(rows) == 6
    hand_id = rows[0][0]
    identities = {("PokerStars", site_hand, variant, seat): (player, game, position)
                  for _hid, seat, player, game, position in rows}
    players = {seat: player for _hid, seat, player, _game, _position in rows}
    games = {game for _hid, _seat, _player, game, _position in rows}
    cursor.execute(
        "SELECT a.actionNo, hp.seatNo, a.actionType FROM HandsActions a "
        "JOIN HandsPlayers hp ON hp.handId=a.handId AND hp.playerId=a.playerId "
        "WHERE a.handId=? AND a.street=0 ORDER BY a.actionNo", (hand_id,),
    )
    assert cursor.fetchall() == [(number, seat, action)
                                 for number, (seat, action) in enumerate(zip(seats, actions, strict=True), 3)]

    def check_caches():
        for table, by_position in (("HudCache", False), ("PositionsCache", True)):
            actual = read_cache_counts(cursor, table=table, player_ids=players.values(), game_ids=games,
                                       statistics=("rfi",), rule_version="1", by_position=by_position)
            assert actual == project_cache_counts(expected_flags, identities, by_position=by_position)

    check_caches()
    for table in ("HudCache", "PositionsCache"):
        fresh_db.rebuild_cache(None, None, table)
    check_caches()
    hud = fresh_db.get_stats_from_hand(hand_id, num_seats=6)
    for decision in expected:
        player = players[decision.key.seat]
        assert (hud[player]["rfi_opp_0"], hud[player]["rfi_0"]) == (
            int(decision.facts["state"] == State.ELIGIBLE), int(decision.facts["done"]),
        )
        # A zero opportunity must render as unavailable, while a measured
        # opportunity with no raise renders as 0.0 percent.
        display = rfi_total(hud, player)[1]
        assert display == ("-" if decision.facts["state"] == State.EXCLUDED
                           else "100.0" if decision.facts["done"] else "0.0")
    # Inject a stored-flag fault without changing the source or cache.
    cursor.execute("UPDATE HandsPlayers SET raiseFirstInChance=0 WHERE handId=? AND seatNo=?",
                   (hand_id, seats[0]))
    try:
        changed = read_hand_flags(cursor, hands=(site_hand,), room="PokerStars",
                                  site_name="PokerStars.COM", variant=variant,
                                  statistics=("rfi",), rule_version="1")
        differences = compare_hand_flags(expected_flags, changed)
        assert len(differences) == 1 and differences[0].key[3] == seats[0]
    finally:
        fresh_db.rollback()
