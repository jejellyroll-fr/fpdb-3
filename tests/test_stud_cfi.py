
from decimal import Decimal
from pathlib import Path

from fpdb_3_legacy import analytics_definitions
from fpdb_3_legacy.analytics_query import Query, run_query
from fpdb_3_legacy.fixed_limit_eligibility import fixed_limit_timeline
from fpdb_3_legacy.stud_cfi import stud_cfi_decisions, summarize_stud_cfi
from tests.helpers.declared_history import NATIVE_POKERSTARS


def test_stud_cfi_skips_forced_bringin_and_stops_after_first_caller():
    decisions = stud_cfi_decisions(
        [
            ("BringIn", "bringin", 1),
            ("A", "folds", 0),
            ("B", "calls", 1),
            ("C", "completes", 2),
        ],
        variant="7stud",
        action_nos=[0, 1, 2, 3],
        street_index=0,
        full_completion_legal={(0, 1): True, (0, 2): True},
    )
    assert decisions is not None
    assert [(d.player, d.action, d.completed) for d in decisions] == [
        ("A", "folds", False),
        ("B", "calls", False),
    ]


def test_stud_cfi_counts_completion_and_only_prior_folds_as_first_in():
    decisions = stud_cfi_decisions(
        [
            ("BringIn", "bringin", 1),
            ("A", "folds", 0),
            ("B", "completes", 2),
            ("C", "raises", 4),
        ],
        variant="studhi",
        action_nos=[0, 1, 2, 3],
        street_index=0,
        full_completion_legal={(0, 1): True},
    )
    assert decisions is not None
    assert len(decisions) == 2
    assert sum(d.completed for d in decisions) == 1


def test_hyphenated_bring_in_is_forced_and_supports_native_completion_detection():
    decisions = stud_cfi_decisions(
        [("BringIn", "bring-in", 0, 0), ("A", "raises", 0, 1)],
        variant="razz",
        street_index=0,
        small_bet=1,
    )
    assert decisions is not None
    assert [(decision.player, decision.completed) for decision in decisions] == [("A", True)]


def test_stud_cfi_keeps_unsupported_variants_distinct():
    assert stud_cfi_decisions([("A", "completes")], variant="razz") is not None
    assert stud_cfi_decisions([("A", "completes")], variant="studhilo") is not None
    assert stud_cfi_decisions([("A", "completes")], variant="27_3draw") is None


def test_stud_cfi_returns_unknown_for_malformed_action_prefix():
    result = summarize_stud_cfi(stud_cfi_decisions([("A",)], variant="7stud"))
    assert (result.numerator, result.denominator, result.unknown, result.value) == (0, 0, 1, None)


def test_stud_cfi_rate_reports_known_zero_and_opportunity_denominator():
    decisions = stud_cfi_decisions(
        [("BringIn", "bringin"), ("A", "folds"), ("B", "calls")],
        variant="7stud",
        action_nos=[0, 1, 2],
        street_index=0,
        full_completion_legal={(0, 1): True, (0, 2): True},
    )
    result = summarize_stud_cfi(decisions)
    assert (result.numerator, result.denominator, result.unknown) == (0, 2, 0)
    assert result.value == 0


def test_stud_cfi_unknown_legal_choices_do_not_enter_known_denominator():
    decisions = stud_cfi_decisions(
        [("BringIn", "bringin"), ("A", "folds"), ("B", "completes")], variant="7stud"
    )
    result = summarize_stud_cfi(decisions)
    assert (result.numerator, result.denominator, result.unknown) == (0, 0, 2)
    assert result.observed_completions == 1
    assert result.value is None


def test_native_raise_to_small_bet_is_completion_and_closes_window():
    decisions = stud_cfi_decisions(
        [
            ("BringIn", "bringin", 2, 2),
            ("Opener", "raises", 2, 4),
            ("Folded", "folds", 0, 0),
            ("Caller", "calls", 2, 4),
        ],
        variant="razz",
        action_nos=[3, 4, 5, 6],
        small_bet=4,
    )
    assert decisions is not None
    assert [(decision.action_index, decision.completed, decision.opportunity) for decision in decisions] == [
        (4, True, None)
    ]


def test_short_stack_without_full_completion_right_is_excluded():
    decisions = stud_cfi_decisions(
        [("BringIn", "bringin"), ("Short", "calls")],
        variant="7stud",
        action_nos=[8, 9],
        street_index=0,
        full_completion_legal={(0, 9): False},
    )
    result = summarize_stud_cfi(decisions)
    assert (result.numerator, result.denominator, result.unknown) == (0, 0, 0)


def test_stud_cfi_does_not_infer_full_completion_from_generic_raise_right():
    actions = [
        ("BringIn", "bringin", Decimal("0.50")),
        ("A", "folds", Decimal("0")),
    ]
    timeline = fixed_limit_timeline(
        {"BLINDSANTES": [], "THIRD": actions},
        ["BLINDSANTES", "THIRD"],
        {"BringIn": Decimal("10"), "A": Decimal("10"), "B": Decimal("10")},
        {0: Decimal("1")},
        max_full_bets=4,
    )
    decision = timeline[(0, 2)]
    assert decision.can_raise is True
    assert decision.can_complete is None

    ledger = stud_cfi_decisions(
        [("BringIn", "bringin"), ("A", "folds")],
        variant="7stud",
        action_nos=[1, 2],
        street_index=0,
        full_completion_legal={(0, 2): decision.can_complete},
    )
    assert ledger is not None
    assert ledger[0].opportunity is None
    result = summarize_stud_cfi(ledger)
    assert (result.numerator, result.denominator, result.unknown, result.value) == (0, 0, 1, None)


def test_stud_cfi_raw_ledger_and_research_definition_reconcile():
    # Independent action ledger: forced bring-in, one fold, then completion;
    # the later call belongs to the after-limper population.
    raw_actions = [
        ("BringIn", "bringin", 1),
        ("Folded", "folds", 0),
        ("Opener", "completes", 2),
        ("Caller", "calls", 2),
    ]
    result = summarize_stud_cfi(
        stud_cfi_decisions(
            raw_actions,
            variant="7stud",
            action_nos=[0, 1, 2, 3],
            street_index=0,
            full_completion_legal={(0, 1): True, (0, 2): True},
        )
    )
    assert (result.numerator, result.denominator, result.unknown) == (1, 2, 0)
    assert result.value == 0.5

    definition = analytics_definitions.load_default_registry().resolve("stud_cfi")
    compiled = analytics_definitions.compile_definition(definition, placeholder="?", backend="sqlite")
    assert compiled.metric == "opportunities"
    assert "NOT EXISTS (SELECT 1 FROM HandsActions prior" in compiled.sql
    assert "A.actionType <> 'bringin'" in compiled.sql
    assert "A.raiseTo = G.smallBlind" in compiled.sql
    assert "A.actionType IN (?, ?)" in compiled.sql
    assert "completes" in compiled.params
    assert "third" in compiled.params
    assert definition.display.label == {
        "en": "Observed first-in Stud completions",
        "fr": "Complétions Stud first-in observées",
    }
    assert "frequency" not in definition.display.label["en"].lower()


def test_stud_cfi_definition_matches_native_parser_action_rows(importer, fresh_db):
    fixture = Path(__file__).parent / "fixtures" / "hands" / "pokerstars" / "stud" / "7stud.txt"
    importer.addImportFile(str(fixture), "PokerStars", source_declaration=NATIVE_POKERSTARS)
    stored, *_ = importer.runImport()
    assert stored == 1

    hand_row = fresh_db.get_cursor()
    hand_row.execute("SELECT DISTINCT handId FROM HandsActions")
    hand_id = hand_row.fetchone()[0]
    hand_row.execute(
        "SELECT playerId, actionType, street, actionNo FROM HandsActions "
        "WHERE handId = ? AND street = 0 ORDER BY actionNo",
        (hand_id,),
    )
    raw = [(r[0], r[1], r[3]) for r in hand_row.fetchall()]
    assert [(action, action_no) for _player, action, action_no in raw] == [
        ("bringin", 4),
        ("calls", 5),
        ("calls", 6),
    ]
    ledger = summarize_stud_cfi(
        stud_cfi_decisions(
            raw,
            variant="7stud",
            action_nos=[4, 5, 6],
            street_index=0,
            full_completion_legal={(0, 5): True},
        )
    )

    result = analytics_definitions.run_definition(
        fresh_db, analytics_definitions.load_default_registry().resolve("stud_cfi")
    )
    row = result.rows[0]
    assert row.opportunities == ledger.numerator == 0


def test_native_razz_completion_raise_to_small_bet_is_recorded(importer, fresh_db):
    fixture = Path(__file__).parent / "fixtures" / "hands" / "pokerstars" / "stud" / "razz.txt"
    importer.addImportFile(str(fixture), "PokerStars", source_declaration=NATIVE_POKERSTARS)
    stored, *_ = importer.runImport()
    assert stored == 1
    cursor = fresh_db.get_cursor()
    cursor.execute(
        "SELECT A.actionType, A.amount, A.raiseTo, A.street, A.actionNo, G.smallBlind, G.bigBet, A.playerId "
        "FROM HandsActions A JOIN Hands H ON H.id = A.handId "
        "JOIN GameTypes G ON G.id = H.gametypeId "
        "WHERE A.street = 0 ORDER BY A.actionNo"
    )
    native = cursor.fetchall()
    assert [(row[0], row[3], row[4]) for row in native] == [
        ("bringin", 0, 3), ("raises", 0, 4), ("calls", 0, 5)
    ]
    assert native[1][1:3] == (2, 4) and native[1][5:7] == (4, 8)
    decision_rows = [(row[7], row[0], row[2], row[4]) for row in native]
    decisions = stud_cfi_decisions(
        [(player, action, None, raise_to) for player, action, raise_to, _action_no in decision_rows],
        variant="razz",
        action_nos=[action_no for _player, _action, _raise_to, action_no in decision_rows],
        street_index=0,
        small_bet=native[0][5],
    )
    assert decisions is not None
    assert [(decision.action_index, decision.completed, decision.opportunity) for decision in decisions] == [
        (4, True, None)
    ]
    result = analytics_definitions.run_definition(
        fresh_db, analytics_definitions.load_default_registry().resolve("stud_cfi")
    )
    assert result.rows[0].opportunities == 1


def test_first_in_filter_negates_the_whole_window(importer, fresh_db):
    """Answering No keeps every decision made after the window closed."""
    fixture = Path(__file__).parent / "fixtures" / "hands" / "pokerstars" / "stud" / "razz.txt"
    importer.addImportFile(str(fixture), "PokerStars", source_declaration=NATIVE_POKERSTARS)
    stored, *_ = importer.runImport()
    assert stored == 1

    selected = {
        first_in: {
            row.group["action_taken"]: row.opportunities
            for row in run_query(
                fresh_db,
                Query(
                    metric="opportunities",
                    filters={"street": ["third"], "stud_first_in": first_in},
                    group_by=("action_taken",),
                ),
            ).rows
        }
        for first_in in (True, False)
    }

    # Third street of this hand: the completion, then a call. The
    # forced bring-in is no decision, so neither answer reports it.
    assert selected == {True: {"raises": 1}, False: {"calls": 1}}
