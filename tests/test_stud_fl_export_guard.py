"""Stud fixed-limit PHH export guard (#1321).

The exporter maps small_bet = gametype bb and big_bet = 2 * bb for every
fixed-limit game. For stud that mapping is only honest when the parser read
real stakes from the hand text: Bovada, Merge, iPoker and PokerTracker write
the placeholder pair "1"/"2" into gametype sb/bb when the text carries no
stakes line (#1311), and the export then declares levels that contradict the
hand's own amounts (measured on the corpus: Bovada stud bets of 0.05/0.10
against declared 2/4), which the importer refuses at re-import. The guard
refuses such exports as unrepresentable instead of emitting the contradicting
document.

Measured on development @ 9162aa46c (405 stud fixed-limit corpus hands):
57 round-trip match, 8 refused, 340 unsupported. The guard must move exactly
the two placeholder-level Bovada cash hands from refused to unsupported and
touch nothing else -- in particular the eleven Fulltilt $2/$4 stud hands whose
genuine decimal-formatted stakes read sb="1.00"/bb="2.00" and round-trip
today (a numeric 1/2 detection would falsely refuse them), the Everleaf hands
with real 0.02/0.05 levels, and the #1219 open-pair refusal, which is a
different rule on real levels and stays out of scope.

#1311 relay (this PR): the parsers no longer write the placeholder pair --
they leave gametype sb/bb None when the hand text states no blind level, so
the guard's missing-levels branch takes over, exactly as the #1334 commit
message documented. The two Bovada cash hands below now parse with
sb/bb None and are refused with the "gametype bb is missing" reason; the
refusal itself (supported=False, lossless=False, kind "unsupported") is
unchanged, and the genuine-levels pins below are untouched.

These tests are the red proof: on the unfixed code the refusal assertions
below fail (the export succeeds or crashes); with the guard they pass. The
pin tests (genuine levels, tournament ordering, PHH re-export) pass on both.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from fpdb_3_legacy import phh_export, phh_import
from fpdb_3_legacy.BovadaToFpdb import Bovada
from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.EverleafToFpdb import Everleaf
from fpdb_3_legacy.FulltiltToFpdb import Fulltilt
from fpdb_3_legacy.MergeToFpdb import Merge
from fpdb_3_legacy.phh_import import PHHImportError

BOVADA_STUD = Path("regression-test-files/cash/Bovada/Stud/7-Stud-USD-2.00-4.00-201205.txt")
FTP_STUD = Path("regression-test-files/cash/FTP/Stud/7-StudHL-USD-2-4-201006.Steal.examples.txt")
EVERLEAF_STUD = Path("regression-test-files/cash/Everleaf/Stud/7-Stud-USD-0.05-0.10.201107.txt")
MERGE_HORSE = Path("regression-test-files/tour/Merge/Mixed/HORSE-Tournament-Freeroll.201107.xml")

# The two corpus hands whose levels were the written placeholder pair "1"/"2"
# under #1334 and are None (missing) under #1311: the export must refuse them
# in both worlds -- with the placeholder reason before, with the
# missing-levels reason now.
MISSING_LEVEL_HANDS = ("2604291510", "2604291787")


def _hand(cls, path: Path, handid: str):
    parser = cls(config=Config(), in_path=str(path), autostart=True)
    for hand in parser.getProcessedHands():
        if hand.handid == handid:
            return hand
    raise AssertionError(f"hand {handid} not found in {path}")


def _bovada(handid: str):
    return _hand(Bovada, BOVADA_STUD, handid)


@pytest.mark.parametrize("handid", MISSING_LEVEL_HANDS)
def test_underivable_levels_are_refused_as_unrepresentable(handid: str) -> None:
    """The exporter must refuse, not emit levels the hand contradicts (#1321).

    #1311 relay: these hands now parse with gametype sb/bb None, so the
    guard's missing-levels branch refuses them (the #1334 placeholder branch
    no longer fires); the refusal kind is unchanged. Renamed from
    test_placeholder_levels_are_refused_as_unrepresentable per the #1334
    owner's sign-off: the test no longer exercises the placeholder branch.
    """
    hand = _bovada(handid)
    assert hand.gametype["sb"] is None
    assert hand.gametype["bb"] is None

    with pytest.raises(PHHImportError) as excinfo:
        phh_export.export_hand_to_phh(hand)

    assert excinfo.value.kind == "unsupported"
    assert "not derivable" in excinfo.value.reason


@pytest.mark.parametrize("handid", MISSING_LEVEL_HANDS)
def test_capability_marks_underivable_stud_fl_unsupported(handid: str) -> None:
    """The capability refuses the export (supported=False, lossless=False)
    with the missing-levels reason -- the #1334 placeholder reason is gone
    now that the parsers leave the levels unset (#1311)."""
    hand = _bovada(handid)

    capability = phh_export.phh_export_capability(hand)

    assert not capability.supported
    assert not capability.lossless
    assert "not derivable" in (capability.reason or "")


def test_genuine_decimal_formatted_levels_still_export() -> None:
    """Fulltilt $2/$4 stud reads sb="1.00"/bb="2.00" -- genuine stakes that a
    numeric 1/2 detection would falsely refuse; they round-trip today and must
    keep exporting."""
    hand = _hand(Fulltilt, FTP_STUD, "11111111813")
    assert str(hand.gametype["sb"]) == "1.00"
    assert str(hand.gametype["bb"]) == "2.00"

    document = phh_export.export_hand_to_phh(hand)

    assert "small_bet" in document


def test_genuine_everleaf_levels_still_export() -> None:
    hand = _hand(Everleaf, EVERLEAF_STUD, "285997460")
    assert str(hand.gametype["bb"]) == "0.05"

    document = phh_export.export_hand_to_phh(hand)

    assert "small_bet" in document


@pytest.mark.parametrize("bb", [None, "0", "not-a-number"])
def test_missing_or_absurd_levels_are_refused(bb) -> None:
    """Synthetic: whatever the parser leaves in gametype bb, a stud fixed-limit
    export without derivable levels is unrepresentable, not a document with
    small_bet 0 or a crash."""
    hand = _hand(Everleaf, EVERLEAF_STUD, "285997460")
    hand.gametype["bb"] = bb

    with pytest.raises(PHHImportError) as excinfo:
        phh_export.export_hand_to_phh(hand)

    assert excinfo.value.kind == "unsupported"
    assert "not derivable" in excinfo.value.reason


def test_written_placeholder_pair_still_refused_synthetic() -> None:
    """Synthetic, world-independent pin of the as-written placeholder branch
    (requested by the #1334 owner at the #1311 sign-off): no corpus parser
    writes the pair "1"/"2" anymore, but the branch exists for third-party
    parsers and old databases, so it keeps its coverage. A genuine-levels
    hand is mutated to the exact written placeholder pair and must be
    refused with the placeholder reason -- not caught by the missing-levels
    branch and not mistaken for genuine decimal-formatted stakes."""
    hand = _hand(Everleaf, EVERLEAF_STUD, "285997460")
    hand.gametype["sb"] = "1"
    hand.gametype["bb"] = "2"

    with pytest.raises(PHHImportError) as excinfo:
        phh_export.export_hand_to_phh(hand)

    assert excinfo.value.kind == "unsupported"
    assert "placeholder" in excinfo.value.reason


def test_tournament_stud_keeps_the_tournament_reason() -> None:
    """Ordering pin: the tournament refusal is returned before the levels
    guard, so Merge HORSE unknown-stakes hands keep their current reason
    (under #1311 they parse with sb/bb None; the levels guard would refuse
    them too, but the tournament reason must win the ordering)."""
    hand = _hand(Merge, MERGE_HORSE, "3648705012")
    assert hand.gametype["sb"] is None
    assert hand.gametype["bb"] is None

    capability = phh_export.phh_export_capability(hand)

    assert not capability.supported
    assert capability.reason == "the PHH importer does not yet model tournament hands"


def test_phh_reimport_reexport_still_works(tmp_path: Path) -> None:
    """Preserved-source pin: a PHH-imported stud fixed-limit hand re-exports
    without refusal and still compares equal -- the levels guard applies to
    natively parsed hands only (it sits after the preserved-source early
    return in _hand_capability_restriction)."""
    hand = _hand(Everleaf, EVERLEAF_STUD, "285997460")
    exported = phh_export.export_hand_to_phh(hand)
    document_path = tmp_path / "hand.phh"
    document_path.write_text(exported, encoding="utf-8")
    items = list(phh_import.iter_documents(document_path))
    document = next((item for item in items if isinstance(item, phh_import.PHHDocument)), None)
    assert document is not None

    rebuilt = phh_import.build_hand(document)

    assert isinstance(getattr(rebuilt, "_phh_source_data", None), dict)
    assert phh_export.export_hand_to_phh(rebuilt)
    assert phh_export.compare_native_round_trip(hand, rebuilt) is None
