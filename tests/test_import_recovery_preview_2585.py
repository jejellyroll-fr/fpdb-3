from dataclasses import replace

import pytest

from fpdb_3_legacy.import_recovery_journal import capture_record
from fpdb_3_legacy.import_recovery_preview import HandState, ParsedRecovery, SavedRecovery, preview_recovery


def setup_record(tmp_path, status="rejected"):
    source = tmp_path / "source.txt"
    source.write_bytes(b"head0001tail")
    record = capture_record(source, "RoomA", 4, 4, "utf-8", "PokerStars", "stars-r0", "parse_error", status)
    state = HandState("RoomA", "0001", 2, "RoomA", "T01", ((2, "hero"),), (("call", "10"),),
                      (), (("hero", "20"),), "0", "USD", True)
    return source, record, state


def preview(record, parsed, matches=(), **kwargs):
    return preview_recovery(record, lambda data, encoding: parsed, lambda *identity: matches,
                            parser_name="PokerStars", parser_version="stars-r1", **kwargs)


def test_relocated_preview_is_readonly_and_scoped(tmp_path):
    source, record, state = setup_record(tmp_path)
    moved = tmp_path / "moved.txt"
    source.rename(moved)
    calls = []

    def parser(data, encoding):
        assert data == b"0001" and encoding == "utf-8"
        return ParsedRecovery("accepted", state)

    def lookup(*identity):
        calls.append(identity)
        return ()

    for _ in range(2):
        result = preview_recovery(record, parser, lookup, parser_name="PokerStars", parser_version="stars-r1",
                                  candidates=(moved,))
        assert (result.status, result.source_status, result.new) == ("recoverable", "relocated", state)
    assert calls == [("RoomA", "RoomA", "0001", 2)] * 2
    assert moved.read_bytes() == b"head0001tail"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["moved.txt"]


def test_rewrite_never_calls_parser_or_lookup(tmp_path):
    source, record, _ = setup_record(tmp_path)
    source.write_bytes(b"head0002tail")

    def forbidden(*args):
        raise AssertionError("unverified source was used")

    result = preview_recovery(record, forbidden, forbidden, parser_name="PokerStars", parser_version="stars-r1")
    assert result.status == result.source_status == "modified"
    source.unlink()
    result = preview_recovery(record, forbidden, forbidden, parser_name="PokerStars", parser_version="stars-r1")
    assert result.status == "missing"


def test_partial_requires_current_revision_and_exact_seat(tmp_path):
    _, record, state = setup_record(tmp_path, "partial")
    old = replace(state, actions=())
    parsed = ParsedRecovery("accepted", state)
    saved = SavedRecovery(old, "rev1")
    assert preview(record, parsed, (saved,), expected_revision="rev1").status == "recoverable"
    assert preview(record, parsed, (saved,), expected_revision="rev2").status == "conflicting"
    assert preview(record, parsed, (saved,)).status == "conflicting"
    assert preview(record, parsed, (replace(saved, state=replace(old, hero_seat=1)),),
                   expected_revision="rev1").status == "conflicting"
    assert preview(record, parsed, (saved, saved), expected_revision="rev1").status == "conflicting"
    assert preview(record, parsed, (SavedRecovery(state, "rev1"),), expected_revision="rev1").status == "unchanged"


@pytest.mark.parametrize("changes", [{"room": "RoomB"}, {"origin_verified": False}])
def test_partial_cannot_recover_against_another_or_unverified_room(tmp_path, changes):
    _, record, state = setup_record(tmp_path, "partial")
    saved = SavedRecovery(replace(state, actions=(), **changes), "rev1")
    result = preview(record, ParsedRecovery("accepted", state), (saved,), expected_revision="rev1")
    assert result.status == "conflicting"
    assert result.old is None


def test_changed_board_cannot_be_treated_as_unchanged(tmp_path):
    _, record, state = setup_record(tmp_path)
    saved = replace(state, board=(("FLOP", ("As", "Kd", "2c")),))
    changed = replace(state, board=(("FLOP", ("As", "Kd", "3c")),))
    assert preview(record, ParsedRecovery("accepted", changed), (SavedRecovery(saved, "rev1"),)).status == "conflicting"


@pytest.mark.parametrize("changes", [
    {"namespace": "RoomB"}, {"origin_verified": False}, {"room": ""}, {"external_id": ""}, {"hero_seat": 0},
])
def test_unproven_or_wrong_identity_is_conflicting(tmp_path, changes):
    _, record, state = setup_record(tmp_path)
    assert preview(record, ParsedRecovery("accepted", replace(state, **changes))).status == "conflicting"


def test_parser_and_outcomes_are_checked(tmp_path):
    _, record, state = setup_record(tmp_path)
    def lookup(*args):
        return ()

    def parser(*args):
        return ParsedRecovery("accepted", state)

    assert preview_recovery(record, parser, lookup, parser_name="Other", parser_version="stars-r1").status == "unsupported"
    assert preview_recovery(record, parser, lookup, parser_name="PokerStars", parser_version="stars-r0").status == "unsupported"
    assert preview(record, ParsedRecovery("unsupported")).status == "unsupported"
    assert preview(record, ParsedRecovery("rejected")).status == "rejected_again"
    assert preview(record, ParsedRecovery("partial", state)).status == "partially_improved"
    assert preview(record, ParsedRecovery("accepted", state),
                   (SavedRecovery(replace(state, rake="1"), "rev"),)).status == "conflicting"
