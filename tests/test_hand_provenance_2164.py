import json

import pytest

from fpdb_3_legacy.hand_provenance import (
    HandProvenance,
    SourceDeclaration,
    SourceKind,
    SourceReason,
    resolve_provenance,
)
from fpdb_3_legacy.HandHistoryConverter import FpdbParseError
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from tests.test_stars_room_boundaries_2163 import history


@pytest.mark.parametrize(
    "header,compatible,declaration,reason",
    [
        ("PokerStars", "PokerStars.COM", None, SourceReason.COMPATIBILITY),
        ("PokerBros", None, None, SourceReason.EXPLICIT),
        (None, None, None, SourceReason.MISSING),
        (
            "PokerStars",
            None,
            SourceDeclaration("Example", SourceKind.CONVERTED, producer="tool",
                              id_namespace="example-original", preserves_source_ids=True),
            SourceReason.DECLARED,
        ),
        ("PokerBros", None, SourceDeclaration("PokerMaster", SourceKind.NATIVE), SourceReason.CONFLICT),
    ],
)
def test_source_decisions_round_trip(header, compatible, declaration, reason):
    decision = resolve_provenance(
        text_format="PokerStars", header_room=header, compatible_room=compatible, declaration=declaration
    )
    assert decision.reason == reason
    assert HandProvenance.from_record(json.loads(json.dumps(decision.to_record()))) == decision
    assert decision.to_record()["certainty"] == decision.certainty.value
    assert decision.resolved == (reason == SourceReason.DECLARED)


@pytest.mark.parametrize(
    ("field", "value"),
    [("version", True), ("room", None), ("room", "  "), ("network", []),
     ("text_format", None), ("evidence", "header"), ("evidence", [None]),
     ("certainty", "provisional"), ("source_hand_id", 123)],
)
def test_invalid_stored_records_cannot_certify_a_source(field, value):
    decision = resolve_provenance(
        text_format="PokerStars", declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)
    )
    record = decision.to_record()
    record[field] = value
    with pytest.raises(ValueError):
        HandProvenance.from_record(record)


def test_invalid_provenance_is_rejected_before_storage():
    from dataclasses import replace
    from types import SimpleNamespace

    from fpdb_3_legacy.hand_provenance import store_hand_provenance

    decision = resolve_provenance(
        text_format="PokerStars", declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)
    )
    invalid = replace(decision, room=None)
    assert not invalid.resolved
    with pytest.raises(ValueError):
        store_hand_provenance(None, [SimpleNamespace(source_provenance=invalid, dbid_hands=1)])


def test_compatibility_is_not_native_proof_and_paths_do_not_change_it(legacy_config):
    results = []
    for path in ("a.txt", "PokerStars.FR/converted.txt"):
        parser = PokerStars(legacy_config, in_path=path, autostart=False)
        hand = parser.processHand(history("PokerStars", 1001))
        results.append(hand.source_provenance)
        assert parser.provenance_counts == {"format_compatibility": 1}
    assert results[0] == results[1]
    assert results[0].kind == SourceKind.UNKNOWN
    assert results[0].room is None
    assert results[0].reason == SourceReason.COMPATIBILITY


def test_native_declaration_and_conflict(legacy_config):
    parser = PokerStars(
        legacy_config,
        in_path="synthetic.txt",
        autostart=False,
        source_declaration=SourceDeclaration("PokerStars.FR", SourceKind.NATIVE),
    )
    hand = parser.processHand(history("PokerStars", 1001))
    assert hand.sitename == "PokerStars.FR"
    assert hand.source_provenance.reason == SourceReason.DECLARED
    with pytest.raises(FpdbParseError, match="Conflicting"):
        parser.processHand(history("PokerBros", 1002))
    assert parser.provenance_counts == {"declared": 1, "conflicting_evidence": 1}


def test_converted_source_is_not_silently_written_as_stars(legacy_config):
    parser = PokerStars(
        legacy_config,
        in_path="synthetic.txt",
        autostart=False,
        source_declaration=SourceDeclaration("Example", SourceKind.CONVERTED, producer="tool"),
    )
    with pytest.raises(FpdbParseError, match="requires lossless provenance storage"):
        parser.processHand(history("PokerStars", 1001))


def test_import_exposes_sanitized_reason_counts(tmp_path, importer):
    path = tmp_path / "synthetic.txt"
    path.write_text("\n".join([history("PokerStars", 1001), history("888Poker", 1002)]))
    assert importer.addImportFile(str(path))
    assert importer.runImport()[0] == 2
    assert importer.provenance_counts == {"format_compatibility": 1, "explicit_header": 1}

@pytest.mark.parametrize(
    "declaration,message,reason",
    [
        (SourceDeclaration("PokerBros", SourceKind.UNKNOWN), "conflicting", SourceReason.CONFLICT),
        (SourceDeclaration("PokerStars.COM", SourceKind.UNKNOWN), "Unverified", SourceReason.UNVERIFIED),
        (SourceDeclaration("MysteryPoker", SourceKind.NATIVE), "Unsupported", SourceReason.UNSUPPORTED),
        (SourceDeclaration("PokerStars on Paddy Power", SourceKind.NATIVE), "not open", SourceReason.CONFLICT),
    ],
)
def test_declaration_must_match_supported_storage(legacy_config, declaration, message, reason):
    parser = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False, source_declaration=declaration)
    with pytest.raises(FpdbParseError, match=message):
        parser.processHand(history("PokerStars", 1001))
    assert parser.provenance_counts == {reason.value: 1}


def test_explicit_header_does_not_prove_native_or_namespace(legacy_config):
    parser = PokerStars(legacy_config, in_path="PokerStars.FR/synthetic.txt", autostart=False)
    hand = parser.processHand(history("Betfair", 1001).replace("Betfair Hand", "Betfair Game"))
    assert hand.sitename == "PokerStars on Betfair"
    assert hand.source_provenance.room == hand.sitename
    assert hand.source_provenance.id_namespace is None
    assert not hand.source_provenance.resolved


def test_namespace_requires_explicit_evidence():
    decision = resolve_provenance(
        text_format="PokerStars", header_room="PokerStars",
        declaration=SourceDeclaration("PokerStars.FR", SourceKind.NATIVE, id_namespace="stars-fr"),
    )
    assert decision.id_namespace == "stars-fr"
    without = resolve_provenance(
        text_format="PokerStars", header_room="PokerStars",
        declaration=SourceDeclaration("PokerStars.FR", SourceKind.NATIVE),
    )
    assert without.id_namespace is None


def test_live_rewind_removes_only_trailing_attempt(legacy_config, monkeypatch):
    from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial

    parser = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False)
    samples = [history("PokerStars", 1001), history("PokerStars", 1002)]
    original = parser.processHand

    def parse_with_incomplete_tail(text):
        hand = original(text)
        if "#1002" in text:
            raise FpdbHandPartial("incomplete")
        return hand

    monkeypatch.setattr(parser, "sanityCheck", lambda: True)
    monkeypatch.setattr(parser, "allHandsAsList", samples.copy)
    monkeypatch.setattr(parser, "processHand", parse_with_incomplete_tail)
    monkeypatch.setattr(parser.error_handler, "should_reset_file_position", lambda *args: True)
    parser.setAutoPop(True)
    parser.start()
    assert parser.provenance_counts == {"format_compatibility": 1}


def test_storage_failure_does_not_commit_reason_counts(tmp_path, importer, monkeypatch):
    import sqlite3

    from fpdb_3_legacy import Hand

    path = tmp_path / "retry.txt"
    path.write_text(history("PokerStars", 1001))
    original = Hand.Hand.assembleHand

    def fail_write(self):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(Hand.Hand, "assembleHand", fail_write)
    assert importer.addImportFile(str(path))
    importer.runImport()
    assert importer.provenance_counts == {}
    monkeypatch.setattr(Hand.Hand, "assembleHand", original)
    importer.storage_fault = None
    assert importer.runImport()[0] == 1
    assert importer.provenance_counts == {"format_compatibility": 1}
