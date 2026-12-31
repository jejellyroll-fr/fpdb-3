"""The PLO4 river family: action lines, denominators and what is gated (#1060).

Every count in this file was read off the hand histories in
``tests/fixtures/analytics/plo_river`` by hand -- ``tests/helpers/plo_river_golden``
holds the tally -- and the tests then check that the engine, the drill-down and
the evidence agree with it. The corpus is deliberately small and awkward: a
check-raise, a checked-back turn, a probe, a hand that ends on the turn, a
flop that was checked through, a second stake, and one hand recorded no-limit.
"""

from __future__ import annotations

from dataclasses import replace
from typing import cast

import pytest

from fpdb_3_legacy import research_browser as rb
from fpdb_3_legacy import research_views as rv
from fpdb_3_legacy.action_lines import ACTION_LINES, ActionLine, LineStep, action_line, describe_line, line_names
from fpdb_3_legacy.analytics_query import Query, compile_query, run_hand_ids, run_query
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.research_evidence import (
    ResponseTally,
    evidence_for_query,
    format_evidence,
    study_evidence,
)
from fpdb_3_legacy.research_studies import (
    StudyUnavailable,
    builtin_studies,
    execute_panel,
    panel_unavailable_reason,
    requirement_coverage,
)
from fpdb_3_legacy.research_uncertainty import (
    ClusterSample,
    clustered_interval,
    design_effect,
    unavailable_note,
    wilson_interval,
)
from fpdb_3_legacy.river_breakeven import (
    REFERENCE_LABEL,
    ImportedReference,
    bluff_breakeven_bp,
    bucket_reference,
    bucket_references,
    reference_for_sizing,
)
from fpdb_3_legacy.sizing_buckets import DEFAULT_BUCKETS
from tests.helpers import plo_river_golden as river
from tests.helpers.analytics_golden import queue_files

_MODULE_STATE: list[object] = []

RIVER_STUDIES = {study.id: study for study in builtin_studies().studies if study.id.startswith("plo_river_")}

BTN_AFTER_BARRELS = "plo_river_srp_btn_after_barrels"
BB_FACING_BARREL = "plo_river_srp_bb_facing_barrel"
BB_FIRST_TO_ACT = "plo_river_srp_bb_after_barrels"
BTN_AFTER_CHECKBACK = "plo_river_srp_btn_after_checkback"
BTN_FACING_PROBE = "plo_river_srp_btn_facing_probe"
BTN_FACING_LEAD = "plo_river_srp_btn_facing_lead_after_barrels"


def _import(directory, files) -> Database:
    """Import one corpus into a fresh database, keeping its importer alive."""
    config = river.build_config(directory)
    database = Database(config)
    database.recreate_tables()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = database
    queue_files(importer, files)
    importer.runImport()
    _MODULE_STATE.append(importer)
    return database


@pytest.fixture(scope="module")
def river_db(tmp_path_factory) -> Database:
    """The eleven four-card river hands, and nothing else."""
    return _import(tmp_path_factory.mktemp("plo-river"), river.river_files())


@pytest.fixture(scope="module")
def mixed_db(tmp_path_factory) -> Database:
    """The same lines as five-card hands too, in one database.

    Variant isolation is only worth testing against a database that actually
    holds the other variant: a filter that is merely declared proves nothing.
    """
    directory = tmp_path_factory.mktemp("plo-river-mixed")
    five = river.five_card_files(directory / "five")
    return _import(directory, [*river.river_files(), *five])


@pytest.fixture(scope="module")
def state_free_db(tmp_path_factory) -> Database:
    """A river database whose hand states were never derived.

    ``HandStates`` is what the feature panels read, so emptying it is exactly the
    database of a user who imported before the classifier existed -- and the
    action studies have to keep working on it.
    """
    database = _import(tmp_path_factory.mktemp("plo-river-no-states"), river.river_files())
    database.get_cursor().execute("DELETE FROM HandStates")
    database.commit()
    return database


def _population(study_id: str, **overrides) -> Query:
    """One shipped river study's population, optionally narrowed for a test."""
    return Query(metric="opportunities", filters={**RIVER_STUDIES[study_id].base_filters, **overrides})


def _total(db: Database, query: Query) -> int:
    return sum(row.opportunities for row in run_query(db, query).rows)


def _frequency(db: Database, query: Query, metric: str) -> tuple[int, int]:
    """One frequency's (numerator, denominator) over a population."""
    result = run_query(db, Query(metric=metric, filters=dict(query.filters)))
    return sum(row.actions for row in result.rows), sum(row.opportunities for row in result.rows)


def _response_counts(db: Database, query: Query) -> dict[str, int]:
    """The response distribution of a population: token -> decisions."""
    result = run_query(db, Query(metric="opportunities", filters=dict(query.filters), group_by=("response",)))
    return {str(row.group["response"]): row.opportunities for row in result.rows if row.opportunities}


# ---------------------------------------------------------------------------
# The corpus itself.
# ---------------------------------------------------------------------------


def test_the_corpus_is_four_card_omaha_at_two_limits_and_one_stake_it_is_not(river_db: Database) -> None:
    cursor = river_db.get_cursor()
    cursor.execute(
        "SELECT H.id, G.category, G.limitType, G.bigBlind FROM Hands H"
        " JOIN Gametypes G ON G.id = H.gametypeId ORDER BY H.id",
    )

    rows = cursor.fetchall()
    assert len(rows) == len(river.river_files()) == len(river.HAND_LINES)
    # The hand id follows the file order of an import, which is what lets the
    # other tests name a hand by its number.
    assert [row[0] for row in rows] == list(range(1, len(rows) + 1))
    assert {(row[1], row[2]) for row in rows} == {("omahahi", "pl"), ("omahahi", "nl")}
    assert [row[3] for row in rows].count(river.MAIN_STAKE_BB) == len(rows) - 1


def test_every_hand_is_classified_on_the_river_including_the_missing_cards(river_db: Database) -> None:
    """The classifier reads the four known cards and leaves the rest unknown."""
    cursor = river_db.get_cursor()
    cursor.execute(
        "SELECT HS.handId, HS.streetName FROM HandStates HS WHERE HS.streetName = 'river' ORDER BY HS.handId",
    )
    classified = {row[0] for row in cursor.fetchall()}

    # The hands that reached a river decision with somebody's cards shown: the
    # hero's own hold is always recorded, so a bet by the hero is classified.
    assert classified == {1, 2, 3, 4, 5, 6, 7, 9, 10, 11}
    assert 8 not in classified, "hand 8 ended on the turn"


# ---------------------------------------------------------------------------
# The named lines, hand-verified.
# ---------------------------------------------------------------------------


def test_a_line_names_the_hands_it_matches_and_nothing_else(river_db: Database) -> None:
    """Each shipped line matched against the hands the histories put on it."""
    expected = {
        # Prefixes are also used for the Wave 2 opportunity reconciliation.
        "srp_btn_raised": set(),
        "srp_btn_open_bb_call": {1, 2, 3, 4, 5, 6, 7, 9, 10},
        "srp_btn_flop_checked": set(),
        "srp_btn_flop_checkthrough": {9},
        "srp_btn_checks_through": set(),
        "srp_btn_checks_through_bb_checked": set(),
        "srp_btn_checks_through_bb_checked_btn_bet": set(),
        "srp_btn_checks_through_bb_bet": set(),
        "srp_btn_two_barrels_bb_checked": {1, 2, 3, 4, 10},
        "srp_btn_two_barrels_bb_checked_btn_bet": {1, 2, 3, 10},
        "srp_btn_two_barrels": {1, 2, 3, 4, 7, 10},
        "srp_btn_two_barrels_bb_bet": {7},
        "srp_btn_flop_barrel_turn_checkback": {5, 6},
        "srp_btn_flop_barrel_turn_checkback_bb_checked": {6},
        "srp_btn_flop_barrel_turn_checkback_bb_bet": {5},
    }

    assert set(expected) == set(ACTION_LINES)
    for name, hands in expected.items():
        query = Query(
            metric="opportunities",
            filters={
                "action_line": name,
                "street": "river",
                "game": river.PLO_RIVER_GAME,
                "limit": "pl",
            },
        )
        assert set(run_hand_ids(river_db, query)) == hands, name


def test_a_line_is_the_exact_history_not_a_subsequence_of_one(tmp_path_factory) -> None:
    """A raise inside the betting a line names takes the hand out of its population.

    Two hands, both a button raise called by the big blind and both reaching the
    river. In the first the flop goes check-bet-raise-re-raise-call: the named
    steps of the barrel line are all in there, in order, which is why a matcher
    that only asks for rising action numbers admitted a raised pot into a
    bet-call study. In the second the river bet is raised and re-raised before
    the fold, so the fold is an answer to the re-raise, not a second answer to
    the bet.

    Both hands are kept out of the eleven-hand corpus on purpose: they are the
    counter-example, not a population.
    """
    database = _import(tmp_path_factory.mktemp("plo-river-raised"), river.raised_line_files())

    # Hand 1 is the raised flop and hand 2 the clean flop, in import order.
    assert set(run_hand_ids(database, _population(BTN_AFTER_BARRELS))) == {2}
    assert set(run_hand_ids(database, _population(BB_FIRST_TO_ACT))) == {2}

    # The second hand still reaches the big blind's answer to the river bet --
    # the raise -- and only that: one opportunity, one raise, no fold.
    assert set(run_hand_ids(database, _population(BB_FACING_BARREL))) == {2}
    assert _frequency(database, _population(BB_FACING_BARREL), "raise_frequency") == (1, 1)
    assert _frequency(database, _population(BB_FACING_BARREL), "fold_frequency") == (0, 1)


def test_a_response_study_measures_answers_and_never_a_bet() -> None:
    """The actor answers a bet, so a bet frequency there could only ever be zero.

    Every context panel of the three response studies has to measure a response:
    fold rate by SPR, by board, by depth. Only the opportunity studies ask what
    the actor does when nobody has bet yet.
    """
    for study_id in (BB_FACING_BARREL, BTN_FACING_PROBE, BTN_FACING_LEAD):
        study = RIVER_STUDIES[study_id]
        metrics = {panel.id: study.panel(panel.id).query.metric for panel in study.panels}
        betting = sorted(name for name, metric in metrics.items() if metric == "bet_frequency")
        assert betting == [], (study_id, betting)
        assert metrics["spr"] == "fold_frequency", study_id


def test_the_bettor_feature_panels_report_a_rate_over_their_own_denominator(river_db: Database) -> None:
    """A profile prevalence is not a conditional response rate, and the panel shows the rate.

    The bettor's known blockers partition the same four opportunities the study
    counts, so each row carries fold out of those decisions -- not the count of
    decisions that merely share a profile.
    """
    study = RIVER_STUDIES[BB_FACING_BARREL]
    for panel_id in ("bettor_blockers", "bettor_hand"):
        compiled = study.panel(panel_id)
        assert compiled.query.metric == "fold_frequency", panel_id
        rows = run_query(river_db, compiled.query).rows
        assert sum(row.opportunities for row in rows) == river.BIG_BLIND_FACING_RIVER_BET["opportunities"]
        assert sum(row.actions for row in rows) == river.BIG_BLIND_FACING_RIVER_BET["fold"]
        execute_panel(river_db, compiled, min_sample=0)


def test_a_step_can_never_name_an_action_the_decision_had_not_seen(river_db: Database) -> None:
    """The ordering bound is the no-future-information rule, and this proves it.

    The button's own river bet is the *decision* the button's study measures, so a
    line that names it as a prior step must match nothing from that seat. The same
    line from the big blind's seat matches the four hands where the button bet.
    """
    whole_line = "srp_btn_two_barrels_bb_checked_btn_bet"

    from_button = _population(BTN_AFTER_BARRELS, action_line=whole_line)
    from_big_blind = _population(BB_FACING_BARREL)

    assert _total(river_db, from_button) == 0
    assert _total(river_db, from_big_blind) == river.BIG_BLIND_FACING_RIVER_BET["opportunities"]


def test_an_unknown_line_is_refused_with_the_ones_that_exist() -> None:
    with pytest.raises(KeyError) as exc:
        compile_query(Query(metric="opportunities", filters={"action_line": "srp_btn_made_up"}))
    assert "srp_btn_two_barrels" in str(exc.value)


def test_a_line_out_of_street_order_is_refused_where_it_is_written() -> None:
    with pytest.raises(ValueError):
        ActionLine(
            name="backwards",
            title="backwards",
            steps=(LineStep("turn", "checks", "BB"), LineStep("flop", "checks", "BB")),
        )


def test_the_line_vocabulary_refuses_a_step_it_could_never_compile() -> None:
    """A typo in the table is an error where it is written, not an empty result."""
    with pytest.raises(ValueError):
        LineStep("showdown", "checks", "BB")
    with pytest.raises(ValueError):
        LineStep("river", "donks", "BB")
    with pytest.raises(ValueError):
        LineStep("river", "checks", "UTG")
    with pytest.raises(ValueError):
        ActionLine(name="  ", title="unnamed", steps=(LineStep("river", "checks", "BB"),))
    with pytest.raises(ValueError):
        ActionLine(name="untitled", title=" ", steps=(LineStep("river", "checks", "BB"),))
    with pytest.raises(ValueError):
        ActionLine(name="empty", title="no steps", steps=())
    with pytest.raises(ValueError):
        ActionLine(name="untyped", title="a string is not a step", steps=("river checks",))  # type: ignore[arg-type]


def test_a_step_says_what_it_is_in_the_words_a_reader_uses() -> None:
    step = LineStep("river", "bets", "BTN")

    assert step.describe() == "BTN bets on the river"
    assert step.as_dict() == {"street": "river", "action": "bets", "position": "BTN"}
    # A step about one player's own history may leave the seat out; the words
    # then read as that player's action rather than inventing a seat.
    assert LineStep("river", "checks").describe() == "checks on the river"
    assert LineStep("river", "checks").as_dict() == {"street": "river", "action": "checks"}


def test_the_shipped_lines_are_named_and_described_from_one_table() -> None:
    assert line_names() == tuple(ACTION_LINES)
    assert describe_line("srp_btn_two_barrels_bb_checked") == ACTION_LINES["srp_btn_two_barrels_bb_checked"].title
    with pytest.raises(KeyError):
        action_line("srp_btn_never_written")

    first_step = ACTION_LINES["srp_btn_two_barrels"].steps[0]
    assert first_step.describe() == "BTN raises on the preflop"
    assert ACTION_LINES["srp_btn_two_barrels"].describe().startswith("BTN raises on the preflop, then BB calls")


# ---------------------------------------------------------------------------
# The button's river decision after two barrels.
# ---------------------------------------------------------------------------


def test_the_button_bets_the_river_over_the_opportunities_the_line_creates(river_db: Database) -> None:
    population = _population(BTN_AFTER_BARRELS)

    bets, decisions = _frequency(river_db, population, "bet_frequency")
    checks, _ = _frequency(river_db, population, "check_frequency")

    assert decisions == river.TWO_BARRELS_BUTTON_RIVER["opportunities"]
    assert bets == river.TWO_BARRELS_BUTTON_RIVER["bet"]
    assert checks == river.TWO_BARRELS_BUTTON_RIVER["check"]
    assert bets + checks == decisions, "the alternative answers must tile the opportunity"


def test_the_button_bet_sizes_land_in_the_buckets_the_histories_use(river_db: Database) -> None:
    result = run_query(
        river_db,
        Query(
            metric="opportunities",
            filters={**_population(BTN_AFTER_BARRELS).filters, "response": "bet"},
            group_by=("sizing_bucket",),
        ),
    )
    measured = {str(row.group["sizing_bucket"]): row.opportunities for row in result.rows if row.opportunities}

    assert measured == river.TWO_BARRELS_BUTTON_SIZING

    sizings = run_query(
        river_db,
        Query(
            metric="average_sizing",
            filters={**_population(BTN_AFTER_BARRELS).filters, "response": "bet"},
            group_by=("sizing_bucket",),
        ),
    )
    bps = {str(row.group["sizing_bucket"]): round(float(cast(float, row.value))) for row in sizings.rows}
    assert bps == {"40-50": 4000, "50-66": 5000, "100-125": 10000}


def test_the_flop_checked_through_is_not_on_the_barrel_line(river_db: Database) -> None:
    """Hand 9 bet the turn but checked the flop, and hand 8 never reached the river."""
    hands = set(run_hand_ids(river_db, _population(BTN_AFTER_BARRELS)))

    assert 9 not in hands
    assert 8 not in hands


# ---------------------------------------------------------------------------
# The big blind answering the bet.
# ---------------------------------------------------------------------------


def test_fold_call_and_raise_share_one_denominator_that_the_drill_down_opens(river_db: Database) -> None:
    population = _population(BB_FACING_BARREL)
    expected = river.BIG_BLIND_FACING_RIVER_BET

    counts = _response_counts(river_db, population)
    assert counts == {
        "fold": expected["fold"],
        "call": expected["call"],
        "raise": expected["raise"],
    }
    assert sum(counts.values()) == expected["opportunities"]

    for response, metric in (
        ("fold", "fold_frequency"),
        ("call", "call_frequency"),
        ("raise", "raise_frequency"),
    ):
        actions, opportunities = _frequency(river_db, population, metric)
        assert (actions, opportunities) == (expected[response], expected["opportunities"])
        drilled = rb.run_drill_down(
            river_db,
            Query(metric=metric, filters=dict(population.filters)),
            numerator_only=True,
        )
        assert drilled.total_matches == actions, response


def test_the_drill_down_lists_the_hands_the_numerator_counted(river_db: Database) -> None:
    query = Query(
        metric="fold_frequency",
        filters={**_population(BB_FACING_BARREL).filters},
    )

    assert set(run_hand_ids(river_db, query, include_numerator=True)) == {1, 10}
    assert set(run_hand_ids(river_db, query)) == set(river.BB_FACING_RIVER_BET)


def test_the_big_blind_checks_and_leads_over_one_opportunity(river_db: Database) -> None:
    population = _population(BB_FIRST_TO_ACT)

    checks, decisions = _frequency(river_db, population, "check_frequency")
    leads, _ = _frequency(river_db, population, "bet_frequency")

    assert decisions == river.BIG_BLIND_RIVER_ACTIONS["opportunities"]
    assert checks == river.BIG_BLIND_RIVER_ACTIONS["check"]
    assert leads == river.BIG_BLIND_RIVER_ACTIONS["bet"]
    assert checks + leads == decisions


def test_the_checked_back_turn_and_the_probe_are_separate_populations(river_db: Database) -> None:
    after_checkback = _population(BTN_AFTER_CHECKBACK)
    facing_probe = _population(BTN_FACING_PROBE)
    facing_lead = _population(BTN_FACING_LEAD)

    assert _frequency(river_db, after_checkback, "bet_frequency") == (
        river.BUTTON_RIVER_AFTER_CHECKBACK["bet"],
        river.BUTTON_RIVER_AFTER_CHECKBACK["opportunities"],
    )
    assert _frequency(river_db, facing_probe, "fold_frequency") == (
        river.BUTTON_FACING_RIVER_PROBE["fold"],
        river.BUTTON_FACING_RIVER_PROBE["opportunities"],
    )
    assert _frequency(river_db, facing_lead, "call_frequency") == (
        river.BUTTON_FACING_RIVER_LEAD_AFTER_BARRELS["call"],
        river.BUTTON_FACING_RIVER_LEAD_AFTER_BARRELS["opportunities"],
    )
    # The three lines are disjoint, which is what makes them separate spots.
    assert not set(run_hand_ids(river_db, after_checkback)) & set(run_hand_ids(river_db, facing_probe))


# ---------------------------------------------------------------------------
# Isolation of variant, limit, stake and room.
# ---------------------------------------------------------------------------


def test_five_card_hands_do_not_enter_the_four_card_population(mixed_db: Database) -> None:
    cursor = mixed_db.get_cursor()
    cursor.execute(
        "SELECT G.category, COUNT(*) FROM Hands H JOIN Gametypes G ON G.id = H.gametypeId GROUP BY G.category",
    )
    by_game = dict(cursor.fetchall())
    # Ten five-card twins: the no-limit hand is the limit-isolation fixture and
    # has none, so the corpus holds eleven four-card hands and ten five-card ones.
    assert by_game == {"omahahi": len(river.river_files()), "5_omahahi": len(river.river_files()) - 1}

    # The same numbers with the other variant present: the game filter is what
    # keeps the five-card hands out, and it is the filter the study declares.
    assert _frequency(mixed_db, _population(BB_FACING_BARREL), "fold_frequency") == (
        river.BIG_BLIND_FACING_RIVER_BET["fold"],
        river.BIG_BLIND_FACING_RIVER_BET["opportunities"],
    )


def test_a_no_limit_hand_is_kept_out_by_the_limit_the_study_declares(river_db: Database) -> None:
    """Hand 11 repeats hand 1's actions at the same stake, one limit away."""
    with_limit = _total(river_db, _population(BTN_AFTER_BARRELS))
    without_limit = _total(
        river_db,
        Query(metric="opportunities", filters={**RIVER_STUDIES[BTN_AFTER_BARRELS].base_filters, "limit": None}),
    )

    assert with_limit == river.TWO_BARRELS_BUTTON_RIVER["opportunities"]
    assert without_limit == with_limit + 1, "the no-limit hand is the one the filter removes"


def test_the_other_stake_is_inside_the_population_until_the_reader_narrows_it(river_db: Database) -> None:
    narrow = _population(BTN_AFTER_BARRELS, stakes=["pl:100"])

    assert _total(river_db, narrow) == river.TWO_BARRELS_BUTTON_RIVER["opportunities"] - 1
    assert 10 not in set(run_hand_ids(river_db, narrow))


def test_a_population_of_two_games_is_reported_rather_than_averaged(mixed_db: Database) -> None:
    evidence = evidence_for_query(
        mixed_db,
        Query(
            metric="opportunities",
            filters={
                "street": "river",
                "pot_type": "single_raised",
                "position": "BTN",
                "action_line": "srp_btn_two_barrels_bb_checked",
            },
        ),
    )

    assert evidence.scope_note
    assert "games" in evidence.scope_note


# ---------------------------------------------------------------------------
# The hand-state features, and the gate that keeps them honest.
# ---------------------------------------------------------------------------


def test_the_bettors_known_blockers_are_joined_to_the_responders_opportunity(river_db: Database) -> None:
    """The bettor's features, on the same hand and street as the response.

    Hand 1: the button (the hero, so its cards are known) holds the nut flush
    blocker. Hands 2 and 10: the button is known and holds an Omaha nut straight
    blocker, which is an "other blocker" rather than a flush one. Hand 3: the
    button bet and folded, so it has no state at all.
    """
    result = run_query(
        river_db,
        Query(
            metric="opportunities",
            filters=dict(_population(BB_FACING_BARREL).filters),
            group_by=("facing_blocker_profile",),
        ),
    )
    profiles = {str(row.group["facing_blocker_profile"]): row.opportunities for row in result.rows}

    assert profiles == {"nut_flush_blocker": 1, "other_blocker": 2, "not_classified": 1}


def test_the_responders_own_unknown_cards_are_never_read_as_a_feature(river_db: Database) -> None:
    """The big blind folded three times; its own state is absent, not "no blocker"."""
    cursor = river_db.get_cursor()
    cursor.execute(
        "SELECT COUNT(*) FROM HandStates HS WHERE HS.streetName = 'river' AND HS.handId = 1",
    )
    assert cursor.fetchone()[0] == 1, "only the button's cards are known in hand 1"

    blocked = run_query(
        river_db,
        Query(
            metric="opportunities",
            filters={**_population(BB_FACING_BARREL).filters, "blocker_none": True},
        ),
    )
    assert sum(row.opportunities for row in blocked.rows) == 0


def test_a_feature_panel_is_gated_by_the_game_the_classifier_reads() -> None:
    panel = next(panel for panel in RIVER_STUDIES[BTN_AFTER_BARRELS].panels if panel.id == "blockers")

    assert panel.requires == ("hand_state",)
    assert panel_unavailable_reason(panel, river.PLO_RIVER_GAME) is None
    for wider in ("5_omahahi", "6_omahahi", "omahahilo"):
        reason = panel_unavailable_reason(panel, wider)
        assert reason is not None
        assert "classifier" in reason


def test_a_feature_panel_is_gated_by_the_population_when_no_bettor_state_is_known(river_db: Database) -> None:
    """Hand 3 alone: the button bet and folded, so the bettor has no known cards."""
    compiled = RIVER_STUDIES[BB_FACING_BARREL].panel("bettor_blockers")
    narrowed = replace(
        compiled, query=Query(metric=compiled.query.metric, filters={**compiled.query.filters, "hand_id": [3]})
    )

    coverage = requirement_coverage(river_db, narrowed)
    assert coverage.decisions == 1
    assert coverage.known["facing_hand_state"] == 0
    with pytest.raises(StudyUnavailable) as exc:
        execute_panel(river_db, narrowed)
    assert "bettor" in str(exc.value)


def test_the_action_studies_answer_without_the_blocker_classifier(state_free_db: Database) -> None:
    """The base study never reads HandStates, so an unclassified database still works."""
    population = _population(BB_FACING_BARREL)

    assert _response_counts(state_free_db, population) == {
        "fold": river.BIG_BLIND_FACING_RIVER_BET["fold"],
        "call": river.BIG_BLIND_FACING_RIVER_BET["call"],
        "raise": river.BIG_BLIND_FACING_RIVER_BET["raise"],
    }
    for panel_id in ("responses", "fold", "call", "raise", "sizing_faced", "hands"):
        execute_panel(state_free_db, RIVER_STUDIES[BB_FACING_BARREL].panel(panel_id), min_sample=0)

    gated = RIVER_STUDIES[BB_FACING_BARREL].panel("bettor_blockers")
    with pytest.raises(StudyUnavailable):
        execute_panel(state_free_db, gated, min_sample=0)


# ---------------------------------------------------------------------------
# The breakeven reference, and the imported one.
# ---------------------------------------------------------------------------


def test_a_pure_bluff_breakeven_is_sizing_arithmetic_only() -> None:
    assert bluff_breakeven_bp(0) is None
    assert bluff_breakeven_bp(5000) == 3333
    assert bluff_breakeven_bp(10000) == 5000
    assert bluff_breakeven_bp(4000) == 2857
    # The reference says what it is, every time it is rendered.
    reference = bucket_reference("100-125")
    assert reference is not None
    assert reference.low.breakeven_fraction == pytest.approx(0.5)
    assert "mathematical reference" in REFERENCE_LABEL
    assert "not a recommendation" in REFERENCE_LABEL


def test_the_sizing_reference_view_shows_the_measurement_next_to_the_arithmetic(river_db: Database) -> None:
    spec = rv.view("sizing_reference")
    reading = rv.sizing_reference(
        river_db,
        spec,
        extra_filters={**_population(BB_FACING_BARREL).filters},
        replace_filters=True,
    )
    rows = {row.bucket: row for row in reading.rows}

    assert rows["100-125"].decisions == 1
    assert rows["100-125"].folds == 0
    assert rows["50-66"].decisions == 2
    assert rows["50-66"].folds == 2
    assert rows["40-50"].decisions == 1
    assert rows["50-66"].breakeven is not None
    assert rows["50-66"].breakeven.low.breakeven_fraction == pytest.approx(1 / 3, abs=1e-3)
    assert "not a recommendation" in reading.note


def test_every_bucket_is_priced_at_its_two_ends_and_rendered_with_its_caveat() -> None:
    priced = bucket_references()
    assert [reference.bucket for reference in priced] == list(DEFAULT_BUCKETS.labels)
    assert all(reference.low.sizing_fraction > 0 for reference in priced)
    # Only the open-ended last bucket has no upper end to price.
    assert priced[-1].high is None

    half_pot = reference_for_sizing(5000)
    assert half_pot is not None
    assert half_pot.breakeven_fraction == pytest.approx(1 / 3, abs=1e-3)
    assert "50.0% pot" in half_pot.as_text()
    assert "33.3%" in half_pot.as_text()
    assert half_pot.as_dict()["label"] == REFERENCE_LABEL
    assert reference_for_sizing(0) is None
    assert bucket_reference("a bucket nobody uses") is None


def test_an_imported_reference_without_its_policy_or_its_origin_is_refused() -> None:
    ImportedReference(
        label="solver river bet",
        fold_frequency_bp=4400,
        policy_context="BTN vs BB SRP river, 100bb, 50% pot, no rake",
        provenance="https://example.invalid/solution, 2026-09-01",
    )
    with pytest.raises(ValueError):
        ImportedReference(label="solver river bet", fold_frequency_bp=4400, policy_context="", provenance="x")
    with pytest.raises(ValueError):
        ImportedReference(label="solver river bet", fold_frequency_bp=4400, policy_context="x", provenance="  ")


# ---------------------------------------------------------------------------
# Uncertainty, and saying when it is unavailable.
# ---------------------------------------------------------------------------


def test_the_interval_widens_for_decisions_that_share_a_player() -> None:
    assert wilson_interval(0, 0) is None
    assert design_effect(0, 0) is None
    assert design_effect(100, 100) == pytest.approx(1.0)
    assert design_effect(100, 4) == pytest.approx(1 + 24 * 0.05)

    independent = clustered_interval(30, 100, 100)
    clustered = clustered_interval(30, 100, 4)
    assert independent is not None and clustered is not None
    assert clustered.high - clustered.low > independent.high - independent.low


def test_an_impossible_count_or_a_missing_cluster_count_is_refused_not_guessed() -> None:
    """The bounds of the interval are a contract, not a best effort."""
    with pytest.raises(ValueError):
        wilson_interval(4, 3)
    with pytest.raises(ValueError):
        wilson_interval(-1, 3)
    with pytest.raises(ValueError):
        wilson_interval(1, 3, level=1.5)
    with pytest.raises(ValueError):
        design_effect(-1, 2)
    with pytest.raises(ValueError):
        design_effect(10, 2, icc=1.0)
    # A population whose clusters are unknown gets no interval at all.
    assert clustered_interval(3, 10, 0) is None
    assert unavailable_note(ClusterSample(decisions=10, hands=10, players=0, sessions=0)).startswith(
        "Uncertainty unavailable",
    )

    sample = ClusterSample(decisions=40, hands=40, players=3, sessions=0)
    assert sample.describe() == "40 decisions, 40 hands, 3 players, sessions not recorded"
    assert ClusterSample(decisions=1, hands=1, players=1, sessions=2).describe().endswith("2 sessions")
    # The sample's own interval is the clustered one, and it renders with both
    # the level and the method so the reader knows how it was widened.
    interval = sample.interval(10)
    assert interval is not None
    assert "(95%, " in interval.as_text()


def test_the_evidence_reports_its_counts_and_its_censoring(river_db: Database) -> None:
    evidence = study_evidence(river_db, RIVER_STUDIES[BB_FACING_BARREL])

    assert evidence.sample.decisions == river.BIG_BLIND_FACING_RIVER_BET["opportunities"]
    assert evidence.sample.hands == river.BIG_BLIND_FACING_RIVER_BET["opportunities"]
    # One seat only: every decision in this population is the big blind's, which
    # is the smallest honest cluster count a study can have.
    assert evidence.sample.players == 1
    assert any("Sparse sample" in note for note in evidence.notes)
    assert evidence.tally("fold").actions == river.BIG_BLIND_FACING_RIVER_BET["fold"]
    assert evidence.tally("call").opportunities == evidence.sample.decisions
    assert evidence.window_start is not None and evidence.window_end is not None
    assert evidence.facing_states_known == 3
    assert any("Showdown censoring" in note for note in evidence.notes)
    assert any("conditioned on the betting" in note for note in evidence.notes)
    assert any("mathematical reference" in note for note in evidence.notes)
    assert evidence.scope_note == "", "one game, one limit and one room are not a mixture"


def test_sessions_are_counted_once_the_database_knows_them(tmp_path_factory) -> None:
    database = _import(tmp_path_factory.mktemp("plo-river-sessions"), river.river_files())
    before = study_evidence(database, RIVER_STUDIES[BB_FACING_BARREL])
    assert before.sample.sessions == 0
    assert "sessions not recorded" in before.sample.describe()

    database.rebuild_sessions()
    after = study_evidence(database, RIVER_STUDIES[BB_FACING_BARREL])
    assert after.sample.sessions >= 1
    assert after.sample.clusters == min(after.sample.players, after.sample.sessions)


def test_an_empty_population_says_so_instead_of_quoting_a_rate(river_db: Database) -> None:
    empty = ClusterSample(decisions=0, hands=0, players=0, sessions=0)
    assert unavailable_note(empty)

    query = Query(
        metric="opportunities",
        filters={**_population(BB_FACING_BARREL).filters, "hand_id": [8]},
    )
    evidence = evidence_for_query(river_db, query, responses=("fold", "call", "raise"))

    assert evidence.sample.decisions == 0
    assert all(tally.rate is None for tally in evidence.responses)
    assert any("absent outcome is not a 0% rate" in note for note in evidence.notes)


# ---------------------------------------------------------------------------
# The pack as the Study Explorer offers it.
# ---------------------------------------------------------------------------


def test_the_evidence_renders_every_count_it_holds_including_the_absent_ones(river_db: Database) -> None:
    evidence = study_evidence(river_db, RIVER_STUDIES[BB_FACING_BARREL])
    rendered = format_evidence(evidence)
    coverage = evidence.feature_coverage_note

    assert "decisions" in rendered.splitlines()[0]
    assert "window:" in rendered
    assert f"fold: {river.BIG_BLIND_FACING_RIVER_BET['fold']}/" in rendered
    assert "Bettor hand state known for" in coverage
    assert evidence.as_dict()["decisions"] == evidence.sample.decisions

    # An outcome nobody had an opportunity for is said in words, never as 0%.
    absent = ResponseTally(
        response="raise",
        actions=0,
        opportunities=0,
        interval=None,
    )
    assert absent.rate is None
    assert absent.as_text() == "raise: no opportunity in this population"
    with pytest.raises(KeyError):
        evidence.tally("limp")


def test_the_dashboard_reports_the_evidence_of_the_population_it_is_showing(river_db: Database) -> None:
    """The counts a reader needs sit on the same model the panels come from."""
    from fpdb_3_legacy.research_study_dashboard import StudyDashboardModel
    from fpdb_3_legacy.research_study_explorer import StudyExplorerModel

    explorer = StudyExplorerModel(builtin_studies())
    dashboard = StudyDashboardModel(
        explorer.open_study(
            BB_FACING_BARREL,
            variable_values={"stakes": ["pl:100"]},
            remember=False,
        ),
    )
    evidence = dashboard.evidence(river_db, responses=("fold", "call", "raise"))

    # The variable narrows the population to the $1/$2 big blind and leaves the
    # $0.50/$1 one in: hand 10 is the only one at the other stake.
    assert evidence.sample.decisions == river.BIG_BLIND_FACING_RIVER_BET["opportunities"] - 1
    assert evidence.tally("call").actions == river.BIG_BLIND_FACING_RIVER_BET["call"]
    assert evidence.window_start is not None
    # The cross-filters a reader adds reach the evidence, as they reach the panels.
    dashboard.add_cross_filter("facing_sizing_bucket", "100-125")
    narrowed = dashboard.evidence(river_db, responses=("fold", "call", "raise"))
    assert narrowed.sample.decisions == 1


def test_the_river_family_is_offered_for_four_card_pot_limit_omaha_only() -> None:
    from fpdb_3_legacy.research_study_explorer import StudyExplorerModel

    explorer = StudyExplorerModel(builtin_studies())
    four = {study.id for study in explorer.studies_for_game(river.PLO_RIVER_GAME)}
    five = {study.id for study in explorer.studies_for_game("5_omahahi")}

    assert set(RIVER_STUDIES) <= four
    assert not set(RIVER_STUDIES) & five

    selection = explorer.open_study(BTN_AFTER_BARRELS, context_filters={"game": "5_omahahi"})
    assert not selection.available


def test_every_river_study_finds_its_spot_and_keeps_a_hands_panel(river_db: Database) -> None:
    for study_id, study in RIVER_STUDIES.items():
        # This older corpus has no two-street check-through. Wave 2 uses
        # its own synthetic corpus to test these two populations.
        if study_id in {"plo_river_srp_bb_facing_pot_after_checks", "plo_river_srp_btn_facing_pot_after_checks"}:
            continue
        assert _total(river_db, study.population_query()) > 0, study_id
        assert any(panel.kind == "hands" for panel in study.panels), study_id
        assert study.games == (river.PLO_RIVER_GAME,), study_id


def test_every_river_panel_answers_or_says_which_feature_is_missing(river_db: Database) -> None:
    for study in RIVER_STUDIES.values():
        for compiled in study.panels_compiled():
            assert compiled.available, f"{study.id}.{compiled.panel_id}"
            if compiled.requires:
                assert requirement_coverage(river_db, compiled).missing is None, compiled.panel_id
            execute_panel(river_db, compiled, min_sample=0)


def test_hand_strength_reports_zero_known_card_coverage_without_inventing_categories(river_db: Database) -> None:
    compiled = RIVER_STUDIES[BTN_FACING_PROBE].panel("strength")

    result = execute_panel(river_db, compiled, min_sample=0)

    assert result.total == 1
    assert result.classified == 0
    assert result.unclassified == 1
    assert result.coverage_bp == 0
    assert not result.rows
    assert any("no decision in this population has a stored hand state" in note for note in result.notes)
