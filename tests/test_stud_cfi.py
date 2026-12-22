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
    assert stud_cfi_decisions([("A", "completes")], variant="razz") is None
    assert stud_cfi_decisions([("A", "completes")], variant="studhilo") is None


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
