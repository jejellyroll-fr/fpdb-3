"""Privacy-boundary regression tests for the population export (#1061).

The #1205 review threads found leaks that criteria-only redaction missed:
room names in the evidence notes, stake values in breakdowns and criteria,
rake exported without its permission, and a requested metric silently
replaced by a default tally. These tests pin the boundary everywhere in
the document, with control tests proving each permission genuinely
discloses when enabled. They share the synthetic corpus with
tests/test_research_export.py, imported below, so both files describe the
same population.
"""

from __future__ import annotations

from typing import Any

import pytest

from fpdb_3_legacy.analytics_query import Query
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.research_export import (
    KIND_OBSERVED_FREQUENCY,
    REDACTED,
    ExportConfig,
    build_export,
    canonical_json,
)
from tests.helpers import analytics_golden as golden
from tests.test_research_export import (
    ACTION_IDS,
    FILE_ID,
    RAKE_CENTS,
    SITE_NAME,
    _observation,
    _tally,
    seed_corpus,
)


@pytest.fixture(scope="module")
def synthetic_db(tmp_path_factory: pytest.TempPathFactory) -> Database:
    """A throwaway SQLite database holding only the synthetic corpus."""
    tmp = tmp_path_factory.mktemp("research-export-privacy")
    config = golden.build_config(tmp)
    database = Database(config)
    database.recreate_tables()
    seed_corpus(database.get_cursor(), "?")
    database.commit()
    return database


# ---------------------------------------------------------------------------
# Review regression tests (#1205 review threads): the privacy boundary must
# hold everywhere in the document, not only in the criteria.
# ---------------------------------------------------------------------------

SECOND_SITE_ID = 1001
SECOND_SITE_NAME = "SecondRoom"
SECOND_GAMETYPE = 3


def _seed_second_room(cursor: Any) -> None:
    """A second synthetic room with two decisions, for the room-leak tests."""
    cursor.execute("INSERT INTO Sites (id, name, code) VALUES (?, ?, ?)", (SECOND_SITE_ID, SECOND_SITE_NAME, "S2"))
    cursor.execute(
        "INSERT INTO Gametypes (id, siteId, currency, type, base, category, limitType, hiLo, mix,"
        " smallBlind, bigBlind, smallBet, bigBet, maxSeats, ante, buyinType)"
        " VALUES (?, ?, 'USD', 'ring', 'hold', 'holdem', 'nl', 'h', 'none', 50, 100, 50, 100, 6, 0, 'regular')",
        (SECOND_GAMETYPE, SECOND_SITE_ID),
    )
    cursor.execute("INSERT INTO Players (id, name, siteId) VALUES (5, 'Echo', ?)", (SECOND_SITE_ID,))
    for hand_id, action, response in ((17, "folds", "fold"), (18, "calls", "call")):
        cursor.execute(
            "INSERT INTO Hands (id, tableName, siteHandNo, gametypeId, fileId, startTime, importTime,"
            " seats, heroSeat, maxPosition, playersVpi, playersAtStreet1, playersAtStreet2,"
            " playersAtStreet3, playersAtStreet4, playersAtShowdown, street0Raises, street1Raises,"
            " street2Raises, street3Raises, street4Raises)"
            " VALUES (?, 'Second Table', ?, ?, ?, '2026-01-01 14:00:00', '2026-01-01 14:00:00',"
            " 6, 1, 3, 2, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0)",
            (hand_id, 9000 + hand_id, SECOND_GAMETYPE, FILE_ID),
        )
        cursor.execute(
            "INSERT INTO HandsPlayers (handId, playerId, seatNo, sitout, startCash, effStack, card1,"
            " card2, common, committed, winnings, rake, rakeDealt, rakeContributed, rakeWeighted,"
            " totalProfit, allInEV)"
            " VALUES (?, 5, 1, false, 10000, 10000, 0, 0, 0, 100, 0, 5, 0, 0, 0, -100, 250)",
            (hand_id,),
        )
        cursor.execute(
            "INSERT INTO HandsActions (handId, playerId, street, actionNo, streetActionNo, actionId,"
            " amount, raiseTo, amountCalled, numDiscarded, actionType, allIn, position)"
            " VALUES (?, 5, 0, 1, 1, ?, 0, 0, 0, 0, ?, false, 1)",
            (hand_id, ACTION_IDS[action], action),
        )
        cursor.execute(
            "INSERT INTO HandsSituations (handId, playerId, actionNo, street, streetName, position,"
            " response, isHero) VALUES (?, 5, 1, 0, 'preflop', 1, ?, false)",
            (hand_id, response),
        )


@pytest.fixture(scope="module")
def two_room_db(tmp_path_factory: pytest.TempPathFactory) -> Database:
    """The synthetic corpus plus a second room: a population spanning rooms."""
    tmp = tmp_path_factory.mktemp("research-export-two-rooms")
    config = golden.build_config(tmp)
    database = Database(config)
    database.recreate_tables()
    cursor = database.get_cursor()
    seed_corpus(cursor, "?")
    _seed_second_room(cursor)
    database.commit()
    return database


def _every_byte(export: Any) -> str:
    """Every rendered byte of an export: document, manifest and CSV."""
    return canonical_json(export.document) + canonical_json(export.manifest) + export.csv_text


def test_room_names_reach_no_note_when_rooms_are_not_permitted(two_room_db: Database) -> None:
    """PRRT_kwDOGzxMPs7GSXHD: evidence notes must respect include_room."""
    export = build_export(two_room_db, Query(metric="fold_frequency", filters={}))

    # The population spans two rooms; the scope annotation the evidence
    # collects names them, and it must not reach the export unredacted.
    assert export.document["population"]["scope"].get("rooms") is None
    assert export.document["disclosure_review"]["room_disclosed"] is False
    for name in (SITE_NAME, SECOND_SITE_NAME):
        assert name not in _every_byte(export), f"room name {name!r} leaked into the export"
        assert all(name not in note for note in export.document["notes"])


def test_room_names_appear_in_notes_only_when_permitted(two_room_db: Database) -> None:
    """Control for the room-note test: permission genuinely discloses."""
    export = build_export(
        two_room_db,
        Query(metric="fold_frequency", filters={}),
        config=ExportConfig(include_room=True),
    )
    assert export.document["population"]["scope"]["rooms"] == sorted([SITE_NAME, SECOND_SITE_NAME])
    assert SITE_NAME in _every_byte(export)


def test_a_requested_frequency_metric_is_exported_even_when_not_tallied(synthetic_db: Database) -> None:
    """PRRT_kwDOGzxMPs7GSXHI: check_frequency must not vanish behind the tallies."""
    export = build_export(synthetic_db, Query(metric="check_frequency", filters={"game": "holdem"}))

    requested = [o for o in export.document["observations"] if o["metric"] == "check_frequency"]
    assert requested, "the requested metric was never exported"
    assert requested[0]["opportunities"] == 12
    assert requested[0]["actions"] == 0
    assert requested[0]["kind"] == KIND_OBSERVED_FREQUENCY


def test_a_custom_numerator_is_not_substituted_by_a_default_tally(synthetic_db: Database) -> None:
    """PRRT_kwDOGzxMPs7GSXHI: the query's own numerator semantics must be exported."""
    export = build_export(
        synthetic_db,
        Query(metric="fold_frequency", filters={"game": "holdem"}, numerator={"position": 1}),
    )

    # The default fold tally (whole population) and the query's own result
    # (position 1 only) are different questions; both may exist, but the
    # query's own must be there, carrying its numerator, with its own counts.
    own = [o for o in export.document["observations"] if o["metric"] == "fold_frequency" and o.get("numerator")]
    assert own, "the query's own result was replaced by the default tally"
    assert own[0]["numerator"] == {"position": 1}
    assert own[0]["actions"] == 4, "position 1 folded in hands 1-4 only"
    assert own[0]["opportunities"] == 12
    # The default tally is still the population's evidence, unchanged.
    assert _tally(export.document, "fold")["actions"] == 7


def test_an_equivalent_numerator_still_deduplicates(synthetic_db: Database) -> None:
    """A numerator that restates the implied one changes nothing: no duplicate."""
    export = build_export(
        synthetic_db,
        Query(metric="fold_frequency", filters={"game": "holdem"}, numerator={"response": "fold"}),
    )
    folds = [o for o in export.document["observations"] if o["metric"] == "fold_frequency"]
    assert len(folds) == 1
    assert folds[0]["actions"] == 7


def test_a_rake_query_without_permission_is_refused(synthetic_db: Database) -> None:
    """PRRT_kwDOGzxMPs7GSXHN: rake leaves the machine only when permitted."""
    with pytest.raises(ValueError, match="include_rake"):
        build_export(synthetic_db, Query(metric="total_rake", filters={"game": "holdem"}))
    with pytest.raises(ValueError, match="include_rake"):
        build_export(synthetic_db, Query(metric="total_rake", filters={}, group_by=("position",)))


def test_a_rake_query_with_permission_exports(synthetic_db: Database) -> None:
    """Control: the permission genuinely enables the rake metric."""
    export = build_export(
        synthetic_db,
        Query(metric="total_rake", filters={"game": "holdem"}),
        config=ExportConfig(include_rake=True),
    )
    rake = _observation(export.document, "total_rake")
    assert rake["value"] == pytest.approx(12 * RAKE_CENTS)
    assert export.document["disclosure_review"]["rake_included"] is True


def test_a_stake_grouping_without_permission_is_refused(synthetic_db: Database) -> None:
    """PRRT_kwDOGzxMPs7GSXHQ: breakdown rows must not name stakes either."""
    with pytest.raises(ValueError, match="include_stakes"):
        build_export(
            synthetic_db,
            Query(metric="fold_frequency", filters={}, group_by=("big_blind",)),
            config=ExportConfig(include_stakes=False),
        )


def test_stake_filters_are_redacted_when_stakes_are_not_permitted(synthetic_db: Database) -> None:
    """PRRT_kwDOGzxMPs7GSXHQ: criteria and manifest description included."""
    for filters in ({"stake_bb": [100, 200]}, {"big_blind": [100, 100]}, {"stakes": "nl:100"}):
        export = build_export(
            synthetic_db,
            Query(metric="fold_frequency", filters=filters),
            config=ExportConfig(include_stakes=False),
        )
        name = next(iter(filters))
        assert export.document["population"]["criteria"][name] == REDACTED
        assert any(redaction["field"] == f"filters.{name}" for redaction in export.document["redactions"])
        rendered = _every_byte(export)
        assert "[100, 200]" not in rendered
        assert "nl:100" not in rendered
        assert export.document["disclosure_review"]["stakes_disclosed"] is False
        assert "stakes_bb_cents" not in export.document["population"]["scope"]


def test_stake_filters_and_groupings_with_permission_export(synthetic_db: Database) -> None:
    """Control: the permission genuinely discloses stakes."""
    export = build_export(
        synthetic_db,
        Query(metric="fold_frequency", filters={"stake_bb": [100, 200]}, group_by=("big_blind",)),
        config=ExportConfig(include_stakes=True),
    )
    assert export.document["population"]["criteria"]["stake_bb"] == [100, 200]
    assert export.document["population"]["scope"]["stakes_bb_cents"] == [100, 200]
    rows = export.document["breakdown"]["rows"]
    assert {row["group"]["big_blind"] for row in rows} == {100, 200}
