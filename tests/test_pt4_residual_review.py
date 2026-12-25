from tools.pt4_betting_oracle import Action, reconstruct
from tools.pt4_residual_review import classify


def test_missing_alignment_does_not_certify_even_a_valid_oracle_result():
    decision = reconstruct({"a": 100, "b": 100}, [Action("a", "fold")], big_blind=1)[0]
    review = classify(decision, alignment_verified=False, source_verified=True, profile_verified=True)
    assert review.legal_state == "UNRESOLVED_ALIGNMENT"
    assert review.definition_status == "UNVERIFIED"


def test_source_and_profile_are_separate_gates():
    assert (
        classify(None, alignment_verified=True, source_verified=False, profile_verified=True).legal_state
        == "MISSING_SOURCE_DATA"
    )
    decision = reconstruct({"a": 2, "b": 10}, [Action("a", "fold")], big_blind=1)[0]
    assert (
        classify(decision, alignment_verified=True, source_verified=True, profile_verified=False).legal_state
        == "UNSUPPORTED_RULE_PROFILE"
    )
    assert (
        classify(decision, alignment_verified=True, source_verified=True, profile_verified=True).legal_state
        == "FULL_RAISE_AVAILABLE"
    )


def test_stack_at_call_is_not_raise_right():
    decision = reconstruct({"a": 1, "b": 10}, [Action("a", "fold")], big_blind=1)[0]
    assert (
        classify(decision, alignment_verified=True, source_verified=True, profile_verified=True).legal_state
        == "INSUFFICIENT_STACK"
    )
