"""Lossless PHH export and semantic round-trip coverage."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from fpdb_3_legacy.phh_export import (
    PHH_EXPORT_CAPABILITIES,
    compare_hand_semantics,
    export_hand_to_phh,
    main,
    phh_export_capability,
    round_trip_phh,
)
from fpdb_3_legacy.phh_import import PHHDocument, PHHImportError, build_hand, iter_documents

FIXTURES = Path(__file__).parent / "fixtures" / "phh"
PHH_FIXTURES = tuple(sorted(FIXTURES.glob("*.phh")))


@pytest.mark.parametrize("fixture", PHH_FIXTURES, ids=lambda path: path.stem)
def test_an_fpdb_hand_exports_and_reimports_with_the_same_semantics(fixture: Path, tmp_path: Path) -> None:
    document = next(item for item in iter_documents(fixture) if isinstance(item, PHHDocument))
    original = build_hand(document)
    # Model a Hand produced by a native room parser: it has no PHH source metadata to copy.
    del original._phh_source_data

    exported = export_hand_to_phh(original)
    path = tmp_path / "roundtrip.phh"
    path.write_text(exported, encoding="utf-8")
    rebuilt = build_hand(next(item for item in iter_documents(path) if isinstance(item, PHHDocument)))

    assert compare_hand_semantics(original, rebuilt) is None


@pytest.mark.parametrize("fixture", PHH_FIXTURES, ids=lambda path: path.stem)
def test_a_phh_hand_keeps_its_semantics_after_export(fixture: Path) -> None:
    document = next(item for item in iter_documents(fixture) if isinstance(item, PHHDocument))
    original, rebuilt, difference = round_trip_phh(document)

    assert difference is None
    assert compare_hand_semantics(original, rebuilt) is None


def test_capability_matrix_covers_every_phh_import_variant() -> None:
    from fpdb_3_legacy.phh_import import GAMES

    assert set(PHH_EXPORT_CAPABILITIES) == set(GAMES)
    assert all(capability.supported and capability.lossless for capability in PHH_EXPORT_CAPABILITIES.values())


def test_unsupported_categories_fail_with_a_specific_reason() -> None:
    capability = phh_export_capability({"base": "hold", "category": "5_omahahi", "limitType": "pl"})

    assert not capability.supported
    assert not capability.lossless
    assert "four hole cards" in capability.reason


def test_ofc_is_explicitly_rejected() -> None:
    capability = phh_export_capability({"base": "ofc", "category": "ofc", "limitType": "pl"})

    assert not capability.supported
    assert not capability.lossless
    assert "no lossless mapping" in capability.reason


def test_hand_with_too_many_known_hole_cards_is_rejected() -> None:
    document = next(item for item in iter_documents(FIXTURES / "pl_omaha.phh") if isinstance(item, PHHDocument))
    hand = build_hand(document)
    hand.holecards["PREFLOP"]["p2"][1].append("2s")

    with pytest.raises(PHHImportError, match="more than 4 private cards"):
        export_hand_to_phh(hand)


def test_hand_with_rake_is_rejected_when_rake_cannot_be_encoded() -> None:
    document = next(item for item in iter_documents(FIXTURES / "nl_holdem_side_pots.phh") if isinstance(item, PHHDocument))
    hand = build_hand(document)
    hand.rake = Decimal(1)

    with pytest.raises(PHHImportError, match="does not represent the rake"):
        export_hand_to_phh(hand)


def test_semantic_diff_identifies_street_player_and_amount() -> None:
    document = next(item for item in iter_documents(FIXTURES / "fl_holdem.phh") if isinstance(item, PHHDocument))
    expected = build_hand(document)
    actual = build_hand(document)
    amount = actual.actions["FLOP"][1][2]
    actual.actions["FLOP"][1] = ("p4", "bets", amount + Decimal(1), False)

    difference = compare_hand_semantics(expected, actual)

    assert difference is not None
    assert difference["field"] == "actions.FLOP[1][2]"
    assert difference["street"] == "FLOP"
    assert difference["player"] == "p4"
    assert difference["expected"] == "2"
    assert difference["actual"] == "3"


def test_cli_imports_and_exports_a_single_hand(tmp_path: Path) -> None:
    source = FIXTURES / "nl_holdem_side_pots.phh"
    destination = tmp_path / "exported.phh"

    assert main([str(source), str(destination)]) == 0
    exported = next(item for item in iter_documents(destination) if isinstance(item, PHHDocument))
    original = build_hand(next(item for item in iter_documents(source) if isinstance(item, PHHDocument)))
    rebuilt = build_hand(exported)
    assert compare_hand_semantics(original, rebuilt) is None
