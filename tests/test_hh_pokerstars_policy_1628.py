"""Privacy policy tests use invented PokerStars histories only."""

from datetime import timedelta

from fpdb_3_legacy.hh_batch.contracts import IdentityPlan, IdRegistry, TransformContext
from fpdb_3_legacy.hh_batch.policies import decode_source, encode_output, policy_for
from tests.helpers.hh_synthetic import HORSE_TRANSCRIPT, PLAYERS, TOURNAMENT_ID, TRANSCRIPT_TITLE, archived


def context():
    return TransformContext(
        IdentityPlan({name: f"Player{i:04d}" for i, name in enumerate(PLAYERS, 1)}),
        IdRegistry(), timedelta(days=-7),
    )


def test_transcript_rewrites_structural_fields_and_preserves_play():
    policy = policy_for("PokerStars")
    source = TRANSCRIPT_TITLE.lower() + "\n" + archived(HORSE_TRANSCRIPT)
    facts = policy.scan(source, 1)
    assert not facts.findings and facts.hands == 3
    ctx = context()
    result = policy.transform(source, ctx, 1)
    assert result.text and not result.findings
    assert all(name not in result.text for name in PLAYERS)
    assert TOURNAMENT_ID not in result.text
    assert "2024/01/08 12:00:00 ET" in result.text
    assert "Dealt to Player0003 [5c 9s Kh]" in result.text
    assert "raises 10 to 20" in result.text
    assert len(ctx.ids.tables["hand"]) == 3
    assert len(ctx.ids.tables["tournament"]) == len(ctx.ids.tables["table"]) == 1
    assert policy.transform(source, ctx, 2).text == result.text


def test_unknown_lines_and_malformed_fields_block():
    policy = policy_for("PokerStars")
    for marker in ("Requested by SECRET", "Table 'SECRET' 8-max", "Alice: private SECRET"):
        source = HORSE_TRANSCRIPT.replace("*** SUMMARY ***", marker + "\n*** SUMMARY ***", 1)
        assert policy.scan(source, 1).findings
        assert policy.transform(source, context(), 1).text is None


def test_chat_is_removed_and_names_are_replaced_only_in_fields():
    policy = policy_for("PokerStars")
    source = HORSE_TRANSCRIPT.replace("Alice", "As").replace("Bob", "folds")
    source = source.replace("*** SUMMARY ***", 'As said, "private marker"\n*** SUMMARY ***', 1)
    facts = policy.scan(source, 1)
    assert not facts.findings
    ctx = context()
    ctx = TransformContext(IdentityPlan({"As": "Player0001", "folds": "Player0002", **{
        n: f"Player{i:04d}" for i, n in enumerate(PLAYERS, 1) if i > 2
    }}), ctx.ids, ctx.time_shift)
    result = policy.transform(source, ctx, 1)
    assert result.text and "private marker" not in result.text
    assert "[As Kd]" in result.text and "Player0002: folds" in result.text
    assert result.masked["chat"] == 1


def test_encoding_and_untrusted_mappings():
    import pytest

    from fpdb_3_legacy.hh_batch.contracts import BatchError

    assert decode_source(b"\xef\xbb\xbfhello\r\nworld") == "hello\nworld"
    assert encode_output("é") == b"\xc3\xa9"
    with pytest.raises(BatchError):
        decode_source(b"\xff")
    policy = policy_for("PokerStars")
    policy.scan(HORSE_TRANSCRIPT, 1)
    ctx = context()
    ctx.ids.tables["hand"] = {"100": "SECRET"}
    assert policy.transform(HORSE_TRANSCRIPT, ctx, 1).text is None


def test_shift_rejects_ambiguous_eastern_wall_times():
    policy = policy_for("PokerStars")
    source = HORSE_TRANSCRIPT.replace("2024/01/15 12:00:00", "2024/11/03 02:30:00", 1)
    ctx = context()
    shifted = TransformContext(ctx.identities, ctx.ids, timedelta(hours=-1))
    result = policy.transform(source, shifted, 1)
    assert result.text is None
    assert any(f.code == "privacy.ambiguous_time" for f in result.findings)
    ambiguous = source.replace("2024/11/03 02:30:00", "2024/11/03 01:30:00", 1)
    result = policy.transform(ambiguous, ctx, 1)
    assert result.text is None
    assert any(f.code == "privacy.ambiguous_time" for f in result.findings)


def test_shift_preserves_elapsed_time_across_spring_transition():
    policy = policy_for("PokerStars")
    source = HORSE_TRANSCRIPT.replace("2024/01/15 12:00:00", "2024/03/10 03:30:00", 1)
    ctx = context()
    shifted = TransformContext(ctx.identities, ctx.ids, timedelta(hours=-1))
    result = policy.transform(source, shifted, 1)
    assert result.text and "2024/03/10 01:30:00 ET" in result.text
