from tools.corpus.decision_reference import COLUMNS, compare_decisions, decisions


def history(stacks, actions):
    seats = "\n".join(f"Seat {i}: {name} (\u0024{stack} in chips)" for i, (name, stack) in enumerate(stacks, 1))
    return (
        "PokerStars Game #synthetic\nTable 'Synthetic' 6-max Seat #2 is the button\n"
        + seats
        + "\nSmall: posts small blind \u00240.05\nBig: posts big blind \u00240.10\n*** HOLE CARDS ***\n"
        + actions
        + "\n*** FLOP *** [2c 3c 4c]\n"
    )


def test_short_all_in_does_not_reopen_prior_actors():
    source = history(
        [("First", "10"), ("Second", "10"), ("Small", "10"), ("Big", "0.40")],
        "First: raises \u00240.20 to \u00240.30\nSecond: calls \u00240.30\nSmall: folds\n"
        "Big: raises \u00240.30 to \u00240.40 and is all-in\nFirst: calls \u00240.10\nSecond: calls \u00240.10",
    )
    result = decisions(source)
    assert result["status"] == "available"
    assert result["flags"]["Big"]["three_bet"] == [True, True]
    assert result["flags"]["First"]["four_bet"] == [False, False]
    blocked = [r for r in result["rows"] if r["reason"] == "raise_not_reopened"]
    assert {r["seat"] for r in blocked} == {1, 2}
    assert {r["facing_seat"] for r in blocked} == {4}


def test_call_only_stack_and_squeeze_are_distinct():
    source = history(
        [("First", "10"), ("Second", "10"), ("Small", "0.20"), ("Big", "10")],
        "First: raises \u00240.20 to \u00240.30\nSecond: calls \u00240.30\n"
        "Small: calls \u00240.15 and is all-in\nBig: raises \u00240.60 to \u00240.90\n"
        "First: folds\nSecond: folds",
    )
    result = decisions(source)
    assert result["status"] == "available"
    assert result["flags"]["Small"]["three_bet"] == [False, False]
    assert result["flags"]["Big"]["squeeze"] == [True, True]
    assert result["flags"]["First"]["four_bet"] == [True, False]


def test_no_responder_and_unreadable_amount_are_explicit():
    source = history(
        [("First", "10"), ("Second", "10"), ("Small", "10"), ("Big", "1")],
        "First: folds\nSecond: raises \u00240.20 to \u00240.30\nSmall: folds\n"
        "Big: raises \u00240.70 to \u00241 and is all-in\nSecond: folds",
    )
    result = decisions(source)
    assert result["status"] == "available"
    assert result["flags"]["Second"]["four_bet"] == [False, False]
    assert any(r["reason"] == "no_responder" and r["seat"] == 2 for r in result["rows"])
    assert decisions(source.replace("to \u00241 and", "to unknown and"))["status"] == "unknown"


def test_compensated_opportunity_swap_reports_both_seats():
    source = history(
        [("First", "10"), ("Second", "10"), ("Small", "10"), ("Big", "10")],
        "First: raises \u00240.20 to \u00240.30\nSecond: folds\nSmall: folds\nBig: calls \u00240.20",
    )
    expected = decisions(source)
    assert expected["status"] == "available"
    observed = {
        name: {column: values[i] for metric, values in flags.items() for i, column in enumerate(COLUMNS[metric])}
        for name, flags in expected["flags"].items()
    }
    observed["First"]["stealChance"] = False
    observed["Big"]["stealChance"] = True
    result = compare_decisions(source, observed)
    assert {(f["seat"], f["metric"]) for f in result["findings"]} == {(1, "steal"), (4, "steal")}


def test_same_size_wrong_aggressor_and_duplicate_join_are_detected():
    source = history(
        [("First", "10"), ("Second", "10"), ("Small", "10"), ("Big", "10")],
        "First: raises $0.20 to $0.30\nSecond: calls $0.30\nSmall: folds\nBig: folds",
    )
    expected = decisions(source)
    observed = {
        name: {column: values[i] for metric, values in flags.items() for i, column in enumerate(COLUMNS[metric])}
        for name, flags in expected["flags"].items()
    }
    actions = [("First", "raises"), ("Second", "calls"), ("Small", "folds"), ("Big", "folds")]
    assert compare_decisions(source, observed, actions)["status"] == "pass"
    swapped = [("Second", "raises"), *actions[1:]]
    findings = compare_decisions(source, observed, swapped)["findings"]
    assert {f["action"] for f in findings if f["reason"] == "source_action_attribution_mismatch"} == {1, 2, 3, 4}
    duplicate = [*actions[:2], actions[1], *actions[2:]]
    findings = compare_decisions(source, observed, duplicate)["findings"]
    assert any(f["reason"] == "source_action_attribution_mismatch" and f["action"] == 3 for f in findings)


def test_numerator_only_and_impossible_opportunity_are_separate_failures():
    source = history(
        [("First", "10"), ("Second", "10"), ("Small", "10"), ("Big", "10")],
        "First: raises $0.20 to $0.30\nSecond: folds\nSmall: folds\nBig: calls $0.20",
    )
    expected = decisions(source)
    observed = {
        name: {column: values[i] for metric, values in flags.items() for i, column in enumerate(COLUMNS[metric])}
        for name, flags in expected["flags"].items()
    }
    observed["First"]["stealDone"] = False
    observed["Big"]["street0_4BChance"] = True
    findings = compare_decisions(source, observed)["findings"]
    assert {(f["seat"], f["metric"], f["reason"]) for f in findings} == {
        (1, "steal", "decision_counter_mismatch"),
        (4, "four_bet", "decision_counter_mismatch"),
    }


def test_missing_source_event_is_reported_at_its_global_action_number():
    source = history(
        [("First", "10"), ("Second", "10"), ("Small", "10"), ("Big", "10")],
        "First: raises $0.20 to $0.30\nSecond: calls $0.30\nSmall: folds\nBig: folds",
    )
    expected = decisions(source)
    observed = {
        name: {column: values[i] for metric, values in flags.items() for i, column in enumerate(COLUMNS[metric])}
        for name, flags in expected["flags"].items()
    }
    actions = [("First", "raises"), ("Second", "calls"), ("Small", "folds"), ("Big", "folds")]
    assert compare_decisions(source, observed, actions)["status"] == "pass"
    findings = compare_decisions(source, observed, actions[:-1])["findings"]
    assert len(findings) == 1
    assert findings[0]["action"] == 4
    assert findings[0]["reason"] == "source_action_attribution_mismatch"
    assert findings[0]["observed"] is None


def test_missing_or_invalid_counters_cannot_pass_as_zero():
    source = history(
        [("First", "10"), ("Second", "10"), ("Small", "10"), ("Big", "10")],
        "First: raises $0.20 to $0.30\nSecond: folds\nSmall: folds\nBig: calls $0.20",
    )
    expected = decisions(source)
    observed = {
        name: {column: values[i] for metric, values in flags.items() for i, column in enumerate(COLUMNS[metric])}
        for name, flags in expected["flags"].items()
    }
    assert compare_decisions(source, observed)["status"] == "pass"
    # Big never has a four-bet opportunity. Missing evidence cannot certify that zero.
    del observed["Big"]["street0_4BChance"]
    observed["Big"]["street0_4BDone"] = None
    observed["Second"]["stealChance"] = "0"
    observed["Small"]["street0_3BChance"] = 2
    findings = compare_decisions(source, observed)["findings"]
    assert {(f["seat"], f["metric"], f["reason"]) for f in findings} == {
        (4, "four_bet", "decision_counter_unavailable"),
        (2, "steal", "decision_counter_invalid"),
        (3, "three_bet", "decision_counter_invalid"),
    }
