from pathlib import Path

from fpdb_3_legacy import analytics_definitions
from fpdb_3_legacy.stud_cfi import stud_cfi_decisions, summarize_stud_cfi


def test_stud_cfi_skips_forced_bringin_and_stops_after_first_caller():
    decisions = stud_cfi_decisions(
        [
            ("BringIn", "bringin", 1),
            ("A", "folds", 0),
            ("B", "calls", 1),
            ("C", "completes", 2),
        ],
        variant="7stud",
        legal_decisions={1: True, 2: True},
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
        legal_decisions={1: True},
    )
    assert decisions is not None
    assert len(decisions) == 2
    assert sum(d.completed for d in decisions) == 1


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
        legal_decisions={1: True, 2: True},
    )
    result = summarize_stud_cfi(decisions)
    assert (result.numerator, result.denominator, result.unknown) == (0, 2, 0)
    assert result.value == 0


def test_stud_cfi_unknown_legal_choices_do_not_enter_known_denominator():
    decisions = stud_cfi_decisions(
        [("BringIn", "bringin"), ("A", "folds"), ("B", "completes")], variant="7stud"
    )
    result = summarize_stud_cfi(decisions)
    assert (result.numerator, result.denominator, result.unknown) == (1, 1, 1)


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
        stud_cfi_decisions(raw_actions, variant="7stud", legal_decisions={1: True})
    )
    assert (result.numerator, result.denominator, result.unknown) == (1, 2, 0)
    assert result.value == 0.5

    definition = analytics_definitions.load_default_registry().resolve("stud_cfi")
    compiled = analytics_definitions.compile_definition(definition, placeholder="?", backend="sqlite")
    assert compiled.metric == "opportunities"
    assert "NOT EXISTS (SELECT 1 FROM HandsActions prior" in compiled.sql
    assert "A.actionType <> 'bringin'" in compiled.sql
    assert "A.actionType = ?" in compiled.sql
    assert "completes" in compiled.params
    assert "third" in compiled.params
    assert definition.display.label["en"] and definition.display.label["fr"]


def test_stud_cfi_definition_matches_native_parser_action_rows(importer, fresh_db):
    fixture = Path(__file__).parent / "fixtures" / "hands" / "pokerstars" / "stud" / "7stud.txt"
    importer.addImportFile(str(fixture), "PokerStars")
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
    ledger = summarize_stud_cfi(stud_cfi_decisions(raw, variant="7stud", legal_decisions={1: True}))

    result = analytics_definitions.run_definition(
        fresh_db, analytics_definitions.load_default_registry().resolve("stud_cfi")
    )
    row = result.rows[0]
    assert row.opportunities == ledger.numerator == 0
