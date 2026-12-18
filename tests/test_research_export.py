"""Privacy-preserving, versioned population exports (#1061).

The issue asks for an opt-in, consumer-neutral export of Research/Study
Explorer observations: aggregate by default, small-cell suppression on by
default, never a screen name or a hand id, deterministic bytes and a manifest
whose hash a consumer can check. These tests pin that contract against a
synthetic corpus written straight into a throwaway SQLite database -- no real
user data anywhere -- plus one pass over the imported golden corpus.

The corpus is seeded through :func:`seed_corpus`, which the live PostgreSQL
parity test reuses with the same rows, so "the export means the same thing on
both backends" is tested rather than assumed.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from fpdb_3_legacy.analytics_query import Cutoff, Query, compile_query, run_hand_ids, run_query
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.research_export import (
    EXPORT_JSON_SCHEMA,
    EXPORT_SCHEMA_ID,
    EXPORT_SCHEMA_VERSION,
    KIND_MODEL_DERIVED,
    KIND_OBSERVED_FREQUENCY,
    KIND_OBSERVED_VALUE,
    REDACTED,
    ExportConfig,
    build_export,
    canonical_json,
    content_hash,
    load_export,
    observation_kind,
    validate_export_document,
    verify_manifest,
)
from tests.helpers import analytics_golden as golden
from tests.helpers import research_export_validator as validator

#: The corpus carries its own synthetic room and action rows, inserted by
#: :func:`seed_corpus` on every backend: the live PostgreSQL schema starts
#: empty where SQLite's ``recreate_tables`` pre-seeds the lookup tables, and
#: the same rows on both is what makes the parity comparison mean something.
#: The ids sit above the pre-seeded ranges so nothing collides on SQLite.
SITE_ID = 1000
SITE_NAME = "SyntheticRoom"
HOLDEM_GAMETYPE = 1
OMAHA_GAMETYPE = 2
FILE_ID = 1

#: The action ids of the corpus's own ``Actions`` rows.
ACTION_IDS = {"calls": 101, "raises": 102, "bets": 103, "folds": 104, "checks": 105}
ACTION_ROWS = (
    (101, "calls", "C"),
    (102, "raises", "R"),
    (103, "bets", "B"),
    (104, "folds", "F"),
    (105, "checks", "K"),
)

#: The synthetic players. They exist only inside the throwaway database; every
#: privacy test asserts their names appear nowhere in an export.
PLAYERS = ((1, "Alpha"), (2, "Bravo"), (3, "Charlie"), (4, "Delta"))

#: One decision per hand, as
#: ``(hand_id, gametype_id, start_time, player_id, position, action, response)``.
#: The counts are chosen so each promise of the contract can fail on its own:
#: a group above the small-cell threshold (position 1, six decisions), groups
#: below it (positions 2 and 3), a whole variant below it (Omaha, four
#: decisions), and an outcome nobody took (no check anywhere).
DECISIONS: tuple[tuple[int, int, str, int, int, str, str], ...] = (
    (1, HOLDEM_GAMETYPE, "2026-01-01 10:00:00", 2, 1, "folds", "fold"),
    (2, HOLDEM_GAMETYPE, "2026-01-01 10:01:00", 2, 1, "folds", "fold"),
    (3, HOLDEM_GAMETYPE, "2026-01-01 10:02:00", 2, 1, "folds", "fold"),
    (4, HOLDEM_GAMETYPE, "2026-01-01 10:03:00", 2, 1, "folds", "fold"),
    (5, HOLDEM_GAMETYPE, "2026-01-01 10:04:00", 2, 1, "calls", "call"),
    (6, HOLDEM_GAMETYPE, "2026-01-01 10:05:00", 2, 1, "calls", "call"),
    (7, HOLDEM_GAMETYPE, "2026-01-01 11:00:00", 3, 2, "folds", "fold"),
    (8, HOLDEM_GAMETYPE, "2026-01-01 11:01:00", 3, 2, "folds", "fold"),
    (9, HOLDEM_GAMETYPE, "2026-01-01 11:02:00", 3, 2, "calls", "call"),
    (10, HOLDEM_GAMETYPE, "2026-01-01 11:03:00", 3, 2, "calls", "call"),
    (11, HOLDEM_GAMETYPE, "2026-01-01 11:04:00", 4, 3, "raises", "raise"),
    (12, HOLDEM_GAMETYPE, "2026-01-01 11:05:00", 4, 3, "folds", "fold"),
    (13, OMAHA_GAMETYPE, "2026-01-01 13:00:00", 2, 1, "folds", "fold"),
    (14, OMAHA_GAMETYPE, "2026-01-01 13:01:00", 2, 1, "folds", "fold"),
    (15, OMAHA_GAMETYPE, "2026-01-01 13:02:00", 2, 1, "calls", "call"),
    (16, OMAHA_GAMETYPE, "2026-01-01 13:03:00", 2, 1, "calls", "call"),
)

#: The rake and all-in EV every synthetic ``HandsPlayers`` row carries, in
#: cents: small round numbers so an export's money aggregates are exact.
RAKE_CENTS = 5
ALL_IN_EV_CENTS = 250

#: Noon splits the corpus: the twelve Hold'em decisions before it, the four
#: Omaha decisions after it.
CUTOFF = Cutoff(datetime(2026, 1, 1, 12, 0, 0))


def _sql(template: str, placeholder: str) -> str:
    """A statement written with ``%s`` markers, rebound to the backend's."""
    return template if placeholder == "%s" else template.replace("%s", placeholder)


def seed_corpus(cursor: Any, placeholder: str = "?") -> None:
    """Write the synthetic corpus through a DB-API cursor.

    Shared with the live PostgreSQL parity test, which calls it with ``%s``:
    the same rows on both backends is what makes the comparison mean
    something. Every name here is synthetic.
    """

    def q(template: str, params: tuple[Any, ...]) -> None:
        cursor.execute(_sql(template, placeholder), params)

    q("INSERT INTO Sites (id, name, code) VALUES (%s, %s, %s)", (SITE_ID, SITE_NAME, "SR"))
    for action_id, name, code in ACTION_ROWS:
        q("INSERT INTO Actions (id, name, code) VALUES (%s, %s, %s)", (action_id, name, code))
    q(
        "INSERT INTO Gametypes (id, siteId, currency, type, base, category, limitType, hiLo, mix,"
        " smallBlind, bigBlind, smallBet, bigBet, maxSeats, ante, buyinType)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
        (
            HOLDEM_GAMETYPE,
            SITE_ID,
            "USD",
            "ring",
            "hold",
            "holdem",
            "nl",
            "h",
            "none",
            50,
            100,
            50,
            100,
            6,
            0,
            "regular",
        ),
    )
    q(
        "INSERT INTO Gametypes (id, siteId, currency, type, base, category, limitType, hiLo, mix,"
        " smallBlind, bigBlind, smallBet, bigBet, maxSeats, ante, buyinType)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
        (
            OMAHA_GAMETYPE,
            SITE_ID,
            "USD",
            "ring",
            "hold",
            "omahahi",
            "pl",
            "h",
            "none",
            100,
            200,
            100,
            200,
            6,
            0,
            "regular",
        ),
    )
    q(
        "INSERT INTO Files (id, file, startTime, lastUpdate) VALUES (%s, %s, %s, %s)",
        (FILE_ID, "synthetic-corpus.txt", "2026-01-01 00:00:00", "2026-01-02 00:00:00"),
    )
    for player_id, name in PLAYERS:
        q("INSERT INTO Players (id, name, siteId) VALUES (%s, %s, %s)", (player_id, name, SITE_ID))
    for hand_id, gametype_id, start_time, player_id, position, action, response in DECISIONS:
        q(
            "INSERT INTO Hands (id, tableName, siteHandNo, gametypeId, fileId, startTime, importTime,"
            " seats, heroSeat, maxPosition, playersVpi, playersAtStreet1, playersAtStreet2,"
            " playersAtStreet3, playersAtStreet4, playersAtShowdown, street0Raises, street1Raises,"
            " street2Raises, street3Raises, street4Raises)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, 6, 1, 3, 2, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0)",
            (hand_id, "Synthetic Table", 9000 + hand_id, gametype_id, FILE_ID, start_time, start_time),
        )
        # Every dealt player gets a HandsPlayers row, as a real import writes;
        # the population's money aggregates still sum over the acting pairs only.
        for seat, (tid, _name) in enumerate(PLAYERS, start=1):
            q(
                "INSERT INTO HandsPlayers (handId, playerId, seatNo, sitout, startCash, effStack, card1,"
                " card2, common, committed, winnings, rake, rakeDealt, rakeContributed, rakeWeighted,"
                " totalProfit, allInEV)"
                " VALUES (%s, %s, %s, false, %s, %s, 0, 0, 0, %s, %s, %s, 0, 0, 0, %s, %s)",
                (
                    hand_id,
                    tid,
                    seat,
                    10000,
                    10000,
                    100,
                    0,
                    RAKE_CENTS,
                    -100,
                    ALL_IN_EV_CENTS,
                ),
            )
        q(
            "INSERT INTO HandsActions (handId, playerId, street, actionNo, streetActionNo, actionId,"
            " amount, raiseTo, amountCalled, numDiscarded, actionType, allIn, position)"
            " VALUES (%s, %s, 0, 1, 1, %s, 0, 0, 0, 0, %s, false, %s)",
            (hand_id, player_id, ACTION_IDS[action], action, position),
        )
        q(
            "INSERT INTO HandsSituations (handId, playerId, actionNo, street, streetName, position,"
            " response, isHero) VALUES (%s, %s, 1, 0, 'preflop', %s, %s, false)",
            (hand_id, player_id, position, response),
        )


@pytest.fixture(scope="module")
def synthetic_db(tmp_path_factory: pytest.TempPathFactory) -> Database:
    """A throwaway SQLite database holding only the synthetic corpus."""
    tmp = tmp_path_factory.mktemp("research-export")
    config = golden.build_config(tmp)
    database = Database(config)
    database.recreate_tables()
    seed_corpus(database.get_cursor(), "?")
    database.commit()
    return database


@pytest.fixture(scope="module")
def golden_db(tmp_path_factory: pytest.TempPathFactory) -> Database:
    """The imported golden corpus: real parsed hands, still no real users."""
    tmp = tmp_path_factory.mktemp("research-export-golden")
    config = golden.build_config(tmp)
    database = Database(config)
    database.recreate_tables()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = database
    for path in golden.golden_files():
        importer.addImportFile(str(path), "PokerStars")
    importer.runImport()
    return database


def _tally(document: dict[str, Any], response: str) -> dict[str, Any]:
    """One response tally of an export document, by response name."""
    for observation in document["observations"]:
        if observation.get("response") == response:
            return observation
    raise KeyError(f"no {response!r} tally; observations: {document['observations']}")


def _observation(document: dict[str, Any], metric: str) -> dict[str, Any]:
    """One observation of an export document, by metric name."""
    for observation in document["observations"]:
        if observation["metric"] == metric:
            return observation
    raise KeyError(f"no {metric!r} observation; observations: {document['observations']}")


# ---------------------------------------------------------------------------
# The counts: exact denominators, zero opportunities, missingness.
# ---------------------------------------------------------------------------


def test_the_tallies_carry_the_exact_denominators(synthetic_db: Database) -> None:
    export = build_export(synthetic_db, Query(metric="fold_frequency", filters={"game": "holdem"}))
    document = export.document

    assert document["sample"] == {"decisions": 12, "hands": 12, "players": 3, "sessions": 0}
    fold = _tally(document, "fold")
    assert (fold["opportunities"], fold["actions"]) == (12, 7)
    assert fold["rate"] == pytest.approx(7 / 12, abs=1e-6)
    assert fold["frequency_bp"] == 7 * 10000 // 12
    assert fold["kind"] == KIND_OBSERVED_FREQUENCY
    assert fold["suppressed"] is False
    call = _tally(document, "call")
    assert (call["opportunities"], call["actions"]) == (12, 4)
    raise_ = _tally(document, "raise")
    assert (raise_["opportunities"], raise_["actions"]) == (12, 1)


def test_a_outcome_nobody_took_is_a_zero_count_not_a_zero_rate(synthetic_db: Database) -> None:
    export = build_export(
        synthetic_db,
        Query(metric="fold_frequency", filters={"game": "holdem"}),
        config=ExportConfig(responses=("fold", "check")),
    )

    # Nobody checked in the corpus: the check tally has the population's
    # denominator and a zero numerator, which is a measured 0%, not an
    # absent one -- the two must not be confused.
    check = _tally(export.document, "check")
    assert (check["opportunities"], check["actions"]) == (12, 0)
    assert check["rate"] == 0.0
    assert check["suppressed"] is False


def test_an_empty_population_reports_zero_opportunities_and_no_rate(synthetic_db: Database) -> None:
    export = build_export(synthetic_db, Query(metric="fold_frequency", filters={"game": "5_omahahi"}))
    document = export.document

    assert document["sample"] == {"decisions": 0, "hands": 0, "players": 0, "sessions": 0}
    for response in ("fold", "call", "raise"):
        tally = _tally(document, response)
        assert tally["opportunities"] == 0
        assert tally["actions"] == 0
        assert tally["rate"] is None
        assert tally["suppressed"] is False, "zero is reported as zero, never as a suppressed cell"
    assert document["breakdown"] is None


def test_the_missingness_states_what_the_corpus_never_classified(synthetic_db: Database) -> None:
    export = build_export(synthetic_db, Query(metric="fold_frequency", filters={"game": "holdem"}))
    missingness = export.document["missingness"]

    # The synthetic corpus writes no HandStates rows: every decision's actor
    # and bettor cards are unknown, and the export says so with the counts
    # rather than silently dropping the population.
    assert missingness["decisions"] == 12
    assert missingness["actor_states_known"] == 0
    assert missingness["facing_states_known"] == 0
    assert any("censoring" in note or "unknown" in note for note in export.document["notes"])


def test_the_cutoff_narrows_every_count_the_export_carries(synthetic_db: Database) -> None:
    export = build_export(
        synthetic_db,
        Query(metric="fold_frequency", filters={}, cutoff=CUTOFF),
    )
    document = export.document

    # Noon cuts the four Omaha decisions (13:00) out; the twelve Hold'em
    # decisions (10:00-11:05) are in. Every count agrees, because the cutoff
    # is threaded through every sub-query, not applied to one of them.
    assert document["sample"]["decisions"] == 12
    assert document["population"]["scope"]["games"] == ["holdem"]
    assert document["population"]["cutoff"] == {
        "start_time": "2026-01-01 12:00:00",
        "provenance": "start_time",
    }
    fold = _tally(document, "fold")
    assert (fold["opportunities"], fold["actions"]) == (12, 7)


# ---------------------------------------------------------------------------
# Variant and stake separation.
# ---------------------------------------------------------------------------


def test_the_scope_names_the_variants_and_stakes_the_population_spans(synthetic_db: Database) -> None:
    export = build_export(synthetic_db, Query(metric="fold_frequency", filters={}))
    scope = export.document["population"]["scope"]

    assert scope["games"] == ["holdem", "omahahi"]
    assert scope["stakes_bb_cents"] == [100, 200]
    assert scope["formats"] == ["cash"]
    assert scope["limits"] == ["nl", "pl"]


def test_a_breakdown_separates_variants_and_stakes_instead_of_averaging_them(synthetic_db: Database) -> None:
    export = build_export(
        synthetic_db,
        Query(metric="fold_frequency", filters={}, group_by=("game", "big_blind")),
    )
    breakdown = export.document["breakdown"]

    assert breakdown["dimensions"] == ["game", "big_blind"]
    rows = {(row["group"]["game"], row["group"]["big_blind"]): row for row in breakdown["rows"]}
    assert set(rows) == {("holdem", 100), ("omahahi", 200)}
    # The Hold'em cell is above the threshold and keeps its counts; the Omaha
    # cell (four decisions) is withheld -- separated, never pooled.
    assert rows[("holdem", 100)]["opportunities"] == 12
    assert rows[("holdem", 100)]["suppressed"] is False
    assert rows[("omahahi", 200)]["suppressed"] is True
    assert "opportunities" not in rows[("omahahi", 200)]


def test_stake_levels_stay_out_when_not_permitted(synthetic_db: Database) -> None:
    export = build_export(
        synthetic_db,
        Query(metric="fold_frequency", filters={}),
        config=ExportConfig(include_stakes=False),
    )

    assert "stakes_bb_cents" not in export.document["population"]["scope"]
    assert any(redaction["field"] == "population.scope.stakes_bb_cents" for redaction in export.document["redactions"])


# ---------------------------------------------------------------------------
# Small-cell suppression and disclosure review.
# ---------------------------------------------------------------------------


def test_cells_below_the_threshold_are_withheld_and_counted(synthetic_db: Database) -> None:
    export = build_export(
        synthetic_db,
        Query(metric="fold_frequency", filters={"game": "holdem"}, group_by=("position",)),
    )
    breakdown = export.document["breakdown"]
    rows = {row["group"]["position"]: row for row in breakdown["rows"]}

    assert rows[1]["opportunities"] == 6 and rows[1]["suppressed"] is False
    assert rows[2]["suppressed"] is True and "opportunities" not in rows[2]
    assert rows[3]["suppressed"] is True and "opportunities" not in rows[3]
    assert breakdown["suppressed_cells"] == 2
    assert export.document["suppression"] == {
        "small_cell_threshold": 5,
        "suppressed_observations": 0,
        "suppressed_cells": 2,
    }
    review = export.document["disclosure_review"]
    assert review["suppressed_cells"] == 2
    assert review["reviewed"] is False


def test_a_whole_population_below_the_threshold_has_its_tallies_withheld(synthetic_db: Database) -> None:
    export = build_export(synthetic_db, Query(metric="fold_frequency", filters={"game": "omahahi"}))

    # Four decisions: every tally is a small cell, so no count leaves the
    # machine -- but the suppression is declared, so a reader can tell a
    # withheld cell from a zero one.
    for response in ("fold", "call", "raise"):
        tally = _tally(export.document, response)
        assert tally["suppressed"] is True
        assert tally["opportunities"] is None
        assert tally["actions"] is None
        assert tally["rate"] is None
    assert export.document["suppression"]["suppressed_observations"] == 3


def test_the_threshold_is_configurable_and_zero_disables_suppression(synthetic_db: Database) -> None:
    export = build_export(
        synthetic_db,
        Query(metric="fold_frequency", filters={"game": "omahahi"}),
        config=ExportConfig(small_cell_threshold=0),
    )

    fold = _tally(export.document, "fold")
    assert fold["suppressed"] is False
    assert (fold["opportunities"], fold["actions"]) == (4, 2)


def test_an_invalid_config_is_refused() -> None:
    with pytest.raises(ValueError, match="small_cell_threshold"):
        ExportConfig(small_cell_threshold=-1)
    with pytest.raises(ValueError, match="small_cell_threshold"):
        ExportConfig(small_cell_threshold=True)
    with pytest.raises(ValueError, match="Unknown responses"):
        ExportConfig(responses=("fold", "shove"))
    with pytest.raises(ValueError, match="intra-cluster"):
        ExportConfig(icc=1.5)


# ---------------------------------------------------------------------------
# Privacy: redaction, refused groupings, no names anywhere.
# ---------------------------------------------------------------------------


def test_identity_filters_are_redacted_and_the_names_reach_no_byte(synthetic_db: Database) -> None:
    export = build_export(
        synthetic_db,
        Query(metric="fold_frequency", filters={"player": ["Bravo", "Charlie"], "game": "holdem"}),
    )

    assert export.document["population"]["criteria"]["player"] == REDACTED
    assert export.document["population"]["criteria"]["game"] == "holdem"
    assert any(redaction["field"] == "filters.player" for redaction in export.document["redactions"])

    # The whole point: no screen name in the document, the manifest or the CSV.
    for name in ("Alpha", "Bravo", "Charlie", "Delta"):
        assert name not in canonical_json(export.document)
        assert name not in canonical_json(export.manifest)
        assert name not in export.csv_text


def test_a_breakdown_keyed_by_identity_is_refused(synthetic_db: Database) -> None:
    with pytest.raises(ValueError, match="keyed by an identity"):
        build_export(synthetic_db, Query(metric="fold_frequency", filters={}, group_by=("player",)))
    with pytest.raises(ValueError, match="keyed by an identity"):
        build_export(synthetic_db, Query(metric="fold_frequency", filters={}, group_by=("session",)))


def test_a_room_grouping_needs_explicit_permission(synthetic_db: Database) -> None:
    with pytest.raises(ValueError, match="include_room"):
        build_export(synthetic_db, Query(metric="fold_frequency", filters={}, group_by=("site",)))

    permitted = build_export(
        synthetic_db,
        Query(metric="fold_frequency", filters={}, group_by=("site",)),
        config=ExportConfig(include_room=True),
    )
    assert permitted.document["population"]["scope"]["rooms"] == [SITE_NAME]
    rows = permitted.document["breakdown"]["rows"]
    assert {row["group"]["site"] for row in rows} == {SITE_NAME}


def test_room_names_are_redacted_by_default(synthetic_db: Database) -> None:
    export = build_export(
        synthetic_db,
        Query(metric="fold_frequency", filters={"site": SITE_NAME}),
    )

    assert export.document["population"]["criteria"]["site"] == REDACTED
    assert "rooms" not in export.document["population"]["scope"]
    assert SITE_NAME not in canonical_json(export.document)


def test_a_paged_query_is_refused(synthetic_db: Database) -> None:
    with pytest.raises(ValueError, match="whole population"):
        build_export(synthetic_db, Query(metric="fold_frequency", filters={}, limit=10))


def test_no_hand_ids_reach_the_export(synthetic_db: Database) -> None:
    export = build_export(
        synthetic_db,
        Query(metric="fold_frequency", filters={"hand_id": [1, 2, 3]}),
    )

    assert export.document["population"]["criteria"]["hand_id"] == REDACTED
    rendered = canonical_json(export.document) + canonical_json(export.manifest) + export.csv_text
    # The hand ids of the corpus must not appear as data anywhere. The criteria
    # keep the shape of the question; the values are gone.
    assert '"hand_id": 1' not in rendered


# ---------------------------------------------------------------------------
# Observed vs model-derived.
# ---------------------------------------------------------------------------


def test_observed_frequencies_and_model_derived_ev_are_labeled_apart(synthetic_db: Database) -> None:
    export = build_export(synthetic_db, Query(metric="all_in_ev", filters={"game": "holdem"}))
    document = export.document

    ev = _observation(document, "all_in_ev")
    assert ev["kind"] == KIND_MODEL_DERIVED
    assert ev["unit"] == "cents"
    # Twelve distinct hand-player pairs in the population, 250 cents each.
    assert ev["value"] == pytest.approx(12 * ALL_IN_EV_CENTS)
    for response in ("fold", "call", "raise"):
        assert _tally(document, response)["kind"] == KIND_OBSERVED_FREQUENCY
    assert any("model_derived" in limit for limit in document["limits"])


def test_the_rake_is_an_observed_value_and_opt_in(synthetic_db: Database) -> None:
    default = build_export(synthetic_db, Query(metric="fold_frequency", filters={"game": "holdem"}))
    assert all(observation["metric"] != "total_rake" for observation in default.document["observations"])

    permitted = build_export(
        synthetic_db,
        Query(metric="fold_frequency", filters={"game": "holdem"}),
        config=ExportConfig(include_rake=True),
    )
    rake = _observation(permitted.document, "total_rake")
    assert rake["kind"] == KIND_OBSERVED_VALUE
    assert rake["value"] == pytest.approx(12 * RAKE_CENTS)


def test_observation_kind_refuses_an_unknown_metric() -> None:
    with pytest.raises(ValueError, match="Unknown metric"):
        observation_kind("made_up_metric")


# ---------------------------------------------------------------------------
# Determinism, manifest hash, round-trip, independent validation.
# ---------------------------------------------------------------------------


def test_the_same_query_produces_byte_identical_exports(synthetic_db: Database) -> None:
    query = Query(metric="fold_frequency", filters={"game": "holdem"}, group_by=("position",))
    first = build_export(synthetic_db, query)
    second = build_export(synthetic_db, query)

    assert canonical_json(first.document) == canonical_json(second.document)
    assert canonical_json(first.manifest) == canonical_json(second.manifest)
    assert first.csv_text == second.csv_text
    assert first.hash == second.hash


def test_the_manifest_hash_verifies_and_detects_tampering(synthetic_db: Database) -> None:
    export = build_export(synthetic_db, Query(metric="fold_frequency", filters={"game": "holdem"}))

    assert verify_manifest(export.manifest, export.document)
    assert export.manifest["content_hash"] == content_hash(export.document)
    assert export.hash.startswith("sha256:")

    tampered = json.loads(json.dumps(export.document))
    tampered["sample"]["decisions"] += 1
    assert not verify_manifest(export.manifest, tampered)


def test_the_export_round_trips_through_disk(synthetic_db: Database, tmp_path: Path) -> None:
    export = build_export(
        synthetic_db,
        Query(metric="fold_frequency", filters={"game": "holdem"}, group_by=("position",)),
        study_id="synthetic-study",
    )
    paths = export.write(tmp_path)

    assert paths["observations"].name == "observations.json"
    assert paths["manifest"].name == "manifest.json"
    assert paths["csv"].name == "observations.csv"
    loaded = load_export(paths["observations"])
    assert loaded == export.document
    manifest = json.loads(paths["manifest"].read_text(encoding="utf-8"))
    assert verify_manifest(manifest, loaded)
    assert manifest["config"]["small_cell_threshold"] == 5
    assert manifest["counts"]["observations"] == len(export.document["observations"])
    # The CSV parses back to the same row count as the document carries.
    csv_lines = paths["csv"].read_text(encoding="utf-8").strip().splitlines()
    expected_rows = 1 + len(export.document["observations"]) + len(export.document["breakdown"]["rows"])
    assert len(csv_lines) == expected_rows


def test_the_document_validates_against_an_independent_validator(synthetic_db: Database) -> None:
    """Round-trip against a validator that shares no code with the writer."""
    export = build_export(
        synthetic_db,
        Query(metric="fold_frequency", filters={"game": "holdem"}, group_by=("position",)),
        config=ExportConfig(include_rake=True),
    )

    # The shipped schema is the contract; this validator is a separate
    # implementation of it, so writer and checker cannot drift together.
    errors = validator.validate_against_schema(export.document, EXPORT_JSON_SCHEMA)
    assert not errors
    # The hash recomputed from scratch matches the manifest's claim.
    assert validator.independent_content_hash(export.document) == export.manifest["content_hash"]
    # And the self-check agrees with the independent one.
    validate_export_document(export.document)


def test_the_independent_validator_catches_a_broken_document(synthetic_db: Database) -> None:
    export = build_export(synthetic_db, Query(metric="fold_frequency", filters={"game": "holdem"}))
    broken = json.loads(json.dumps(export.document))
    del broken["sample"]
    broken["observations"][0]["kind"] = "vibes"

    errors = validator.validate_against_schema(broken, EXPORT_JSON_SCHEMA)
    assert any("sample" in error for error in errors)
    assert any("kind" in error for error in errors)
    with pytest.raises(ValueError, match="missing 'sample'"):
        validate_export_document(broken)


# ---------------------------------------------------------------------------
# Schema version gates.
# ---------------------------------------------------------------------------


def test_a_newer_schema_version_is_refused(synthetic_db: Database, tmp_path: Path) -> None:
    export = build_export(synthetic_db, Query(metric="fold_frequency", filters={"game": "holdem"}))
    document = json.loads(json.dumps(export.document))
    document["schema_version"] = EXPORT_SCHEMA_VERSION + 1

    with pytest.raises(ValueError, match="newer than"):
        validate_export_document(document)
    path = tmp_path / "newer.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(ValueError, match="newer than"):
        load_export(path)


def test_a_foreign_or_broken_document_is_refused() -> None:
    with pytest.raises(ValueError, match="unknown export schema"):
        validate_export_document({"schema": "other-tool", "schema_version": 1})
    with pytest.raises(ValueError, match="schema_version"):
        validate_export_document({"schema": EXPORT_SCHEMA_ID, "schema_version": "one"})
    with pytest.raises(ValueError, match="missing"):
        validate_export_document(
            {
                "schema": EXPORT_SCHEMA_ID,
                "schema_version": EXPORT_SCHEMA_VERSION,
                "kind": "aggregate_population_observations",
            },
        )
    with pytest.raises(ValueError, match="unknown observation kind"):
        validate_export_document(
            {
                "schema": EXPORT_SCHEMA_ID,
                "schema_version": EXPORT_SCHEMA_VERSION,
                "kind": "aggregate_population_observations",
                "generator": {},
                "population": {},
                "sample": {"decisions": 0, "hands": 0, "players": 0, "sessions": 0},
                "missingness": {},
                "observations": [{"metric": "m", "kind": "vibes"}],
                "suppression": {},
                "redactions": [],
                "notes": [],
                "limits": [],
                "disclosure_review": {},
            },
        )


def test_the_writer_stamps_the_current_schema_version(synthetic_db: Database) -> None:
    export = build_export(synthetic_db, Query(metric="fold_frequency", filters={"game": "holdem"}))
    assert export.document["schema"] == EXPORT_SCHEMA_ID
    assert export.document["schema_version"] == EXPORT_SCHEMA_VERSION
    assert export.document["kind"] == "aggregate_population_observations"
    assert export.manifest["schema_version"] == EXPORT_SCHEMA_VERSION


# ---------------------------------------------------------------------------
# Drill-down consistency: the export counts what the drill-down opens.
# ---------------------------------------------------------------------------


def test_the_breakdown_sums_to_the_ungrouped_population(synthetic_db: Database) -> None:
    grouped = build_export(
        synthetic_db,
        Query(metric="fold_frequency", filters={"game": "holdem"}, group_by=("position",)),
    )
    ungrouped = build_export(synthetic_db, Query(metric="fold_frequency", filters={"game": "holdem"}))

    kept = [row for row in grouped.document["breakdown"]["rows"] if not row["suppressed"]]
    suppressed = [row for row in grouped.document["breakdown"]["rows"] if row["suppressed"]]
    # The kept rows plus the withheld cells account for the whole population:
    # suppression hides cells, it does not lose them.
    assert sum(row["opportunities"] for row in kept) == 6
    assert len(suppressed) == 2
    assert ungrouped.document["sample"]["decisions"] == 12


def test_a_frequency_rows_hand_count_matches_the_drill_down(synthetic_db: Database) -> None:
    """The hands a row counted are exactly the hands the drill-down opens."""
    query = Query(
        metric="hand_frequency",
        filters={"game": "holdem"},
        numerator={"response": "fold"},
        group_by=("position",),
    )
    export = build_export(synthetic_db, query)

    for row in export.document["breakdown"]["rows"]:
        if row["suppressed"]:
            continue
        position = row["group"]["position"]
        drilled = run_hand_ids(
            synthetic_db,
            Query(metric="hand_frequency", filters={"game": "holdem", "position": position}),
        )
        assert row["opportunities"] == len(drilled)
        assert row["actions"] == sum(
            1
            for hand_id in drilled
            if run_query(
                synthetic_db,
                Query(
                    metric="hand_frequency",
                    filters={"game": "holdem", "position": position, "hand_id": [hand_id]},
                    numerator={"response": "fold"},
                ),
            )
            .rows[0]
            .actions
        )


def test_the_export_agrees_with_the_engine_on_the_golden_corpus(golden_db: Database) -> None:
    """On real parsed hands, the export's rows are the engine's rows."""
    query = Query(metric="fold_frequency", filters={"game": "holdem", "street": "flop"}, group_by=("position",))
    export = build_export(golden_db, query)
    engine_rows = run_query(golden_db, query).rows

    exported = {
        tuple(sorted(row["group"].items())): row
        for row in export.document["breakdown"]["rows"]
        if not row["suppressed"]
    }
    assert len(exported) <= len(engine_rows)
    for engine_row in engine_rows:
        key = tuple(sorted((name, engine_row.group[name]) for name in query.group_by))
        if engine_row.opportunities < 5:
            assert key not in exported, "a small cell must be withheld, not exported"
            continue
        row = exported[key]
        assert row["opportunities"] == engine_row.opportunities
        assert row["actions"] == engine_row.actions
        assert row["frequency_bp"] == engine_row.frequency_bp
    validate_export_document(export.document)
    assert not validator.validate_against_schema(export.document, EXPORT_JSON_SCHEMA)


# ---------------------------------------------------------------------------
# The new engine vocabulary the export reads (compile-level PostgreSQL parity).
# ---------------------------------------------------------------------------


def test_the_stake_and_format_dimensions_compile_for_postgresql() -> None:
    compiled = compile_query(
        Query(metric="opportunities", filters={}, group_by=("game", "big_blind", "format")),
        "%s",
        "postgresql",
    )

    assert compiled.sql.count("%s") == len(compiled.params)
    bare = compiled.sql.replace("%%", "").replace("%s", "")
    assert "%" not in bare


def test_the_rake_metric_compiles_for_postgresql() -> None:
    compiled = compile_query(Query(metric="total_rake", filters={"game": "holdem"}), "%s", "postgresql")

    assert compiled.player_sql is not None
    assert "rake" in compiled.player_sql
    assert compiled.sql.count("%s") == len(compiled.params)


def test_the_new_dimensions_group_on_sqlite(synthetic_db: Database) -> None:
    result = run_query(
        synthetic_db,
        Query(metric="opportunities", filters={}, group_by=("game", "big_blind", "format")),
    )
    rows = {(row.group["game"], row.group["big_blind"], row.group["format"]): row.opportunities for row in result.rows}
    assert rows == {("holdem", 100, "cash"): 12, ("omahahi", 200, "cash"): 4}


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
