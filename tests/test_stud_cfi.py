from fpdb_3_legacy.stud_cfi import stud_cfi_decisions


def test_stud_cfi_skips_forced_bringin_and_stops_after_first_caller():
    decisions = stud_cfi_decisions(
        [
            ("BringIn", "bringin", 1),
            ("A", "folds", 0),
            ("B", "calls", 1),
            ("C", "completes", 2),
        ],
        variant="7stud",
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
    )
    assert decisions is not None
    assert len(decisions) == 2
    assert sum(d.completed for d in decisions) == 1


def test_stud_cfi_keeps_unsupported_variants_distinct():
    assert stud_cfi_decisions([("A", "completes")], variant="razz") is None
    assert stud_cfi_decisions([("A", "completes")], variant="studhilo") is None


def test_stud_cfi_returns_unknown_for_malformed_action_prefix():
    assert stud_cfi_decisions([("A",)], variant="7stud") is None
