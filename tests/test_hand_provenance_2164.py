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
            SourceDeclaration("Example", SourceKind.CONVERTED, producer="tool"),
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
    assert decision.resolved == (reason in (SourceReason.DECLARED, SourceReason.EXPLICIT))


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
    path.write_text("\n".join([history("PokerStars", 1001), history("MPLPoker", 1002)]))
    assert importer.addImportFile(str(path))
    assert importer.runImport()[0] == 1
    assert importer.provenance_counts == {"format_compatibility": 1, "unsupported_room": 1}
