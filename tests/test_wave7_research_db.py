"""Wave 7 SQLite persistence, filtering, identity, and ledger checks."""

from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path

from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.research_draw_advantage import DrawRuleProfile, run_draw_advantage_research
from tests.helpers.declared_history import NATIVE_POKERSTARS

ROOT = Path(__file__).resolve().parents[1]
FIVE_CARD = ROOT / "tests/fixtures/hands/pokerstars/draw/5card_draw.txt"
TRIPLE_DRAW = ROOT / "tests/fixtures/hands/pokerstars/draw/triple_draw.txt"


def _copy_with_unique_hand_number(source: Path, destination: Path, hand_number: int) -> Path:
    contents = source.read_text(encoding="utf-8")
    contents, changed = re.subn(r"(?<=#)\d+", str(hand_number), contents, count=1)
    assert changed == 1, source
    destination.write_text(contents, encoding="utf-8")
    return destination


def _profile(_hand) -> DrawRuleProfile:
    # Test-only rules make the positive eligibility ledger reproducible.
    return DrawRuleProfile("wave7-fixture-cap-v1", {0: Decimal("1"), 1: Decimal("1")}, 4)


def _report(db, config, filters):
    return run_draw_advantage_research(
        db,
        filters,
        load_hand=lambda selected: hand_factory(selected, config, db),
        rule_profile_for_hand=_profile,
    )


def _assert_rate_ledger_reconciles(report) -> None:
    for rate in report.rates:
        rows = [
            row for row in report.decision_ledger
            if (row["variant"], row["rule_version"], row["draw_number"], row["metric"])
            == (rate.variant, rate.rule_version, rate.draw_number, rate.metric)
        ]
        assert sum(row["state"] == "eligible" for row in rows) == rate.denominator
        assert sum(row["state"] == "unknown" for row in rows) == rate.unknown
        assert sum(row["state"] == "unsupported" for row in rows) == rate.unsupported
        assert sum(row["numerator"] is True for row in rows) == rate.numerator
        assert len({tuple(row["decision_id"]) for row in rows}) <= len(rows)


def test_wave7_sqlite_import_filter_identity_ledger_matrix_and_rebuild(
    importer, fresh_db, legacy_config, tmp_path
) -> None:
    copies = [
        _copy_with_unique_hand_number(FIVE_CARD, tmp_path / f"five-{index}.txt", 9_700_000_000 + index)
        for index in range(8)
    ]
    for copy in copies:
        importer.addImportFile(str(copy), "PokerStars", source_declaration=NATIVE_POKERSTARS)
    assert importer.runImport()[0] == len(copies)

    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT siteHandNo FROM Hands ORDER BY siteHandNo")
    hand_ids = {row[0] for row in cursor.fetchall()}

    first = _report(fresh_db, legacy_config, {"game": ["fivedraw"]})
    assert first.coverage["candidate_hands"] == len(copies)
    assert first.coverage["draw_hands"] == len(copies)
    assert first.coverage["decision_contexts"] > len(copies)
    assert {row["hand_id"] for row in first.decision_ledger} == hand_ids
    assert all(isinstance(row["player_id"], str) for row in first.decision_ledger)
    assert all(row["decision_id"][0] == row["database_hand_id"] for row in first.decision_ledger)
    assert all(row["site_hand_id"] == row["hand_id"] for row in first.decision_ledger)
    assert {rate.rule_version for rate in first.rates} == {"wave7-fixture-cap-v1"}
    assert {rate.metric for rate in first.rates} == {
        "bet_draw_advantage",
        "bet_draw_disadvantage",
        "bet_equal_draw",
        "bet_pat_vs_draw",
        "fold_vs_pat",
        "raise_pat_vs_draw",
        "check_raise_draw_disadvantage",
    }
    _assert_rate_ledger_reconciles(first)

    matrix_cells = [cell for group in first.draw_matrix for cell in group["pairwise_cells"]]
    assert matrix_cells
    assert all(cell["hand_id"] in hand_ids for cell in matrix_cells)
    assert all(cell["decision_id"][0] == cell["database_hand_id"] for cell in matrix_cells)
    assert all(cell["site_hand_id"] == cell["hand_id"] for cell in matrix_cells)
    assert all(group["pairwise_cell_count"] == len(group["pairwise_cells"]) for group in first.draw_matrix)

    filtered_player = _report(
        fresh_db, legacy_config, {"game": ["fivedraw"], "player": "Player1"}
    )
    assert 0 < filtered_player.coverage["candidate_hands"] <= first.coverage["candidate_hands"]
    assert any(row["player_id"] == "Player1" for row in filtered_player.decision_ledger)

    triple = _copy_with_unique_hand_number(TRIPLE_DRAW, tmp_path / "triple.txt", 9_700_001_000)
    importer.addImportFile(str(triple), "PokerStars", source_declaration=NATIVE_POKERSTARS)
    assert importer.runImport()[0] > 0
    incremental = _report(fresh_db, legacy_config, {})
    variants = {rate.variant for rate in incremental.rates}
    assert "fivedraw" in variants
    assert any(variant.startswith("27_") for variant in variants)
    assert incremental.coverage["candidate_hands"] > first.coverage["candidate_hands"]
    _assert_rate_ledger_reconciles(incremental)

    by_variant = _report(fresh_db, legacy_config, {"game": ["fivedraw"]})
    assert by_variant.rates == first.rates
    assert by_variant.decision_ledger == first.decision_ledger
    assert by_variant.draw_matrix == first.draw_matrix

    importer.addImportFile(str(triple), "PokerStars", source_declaration=NATIVE_POKERSTARS)
    importer.runImport()
    fresh_db.rebuild_cache(None, None, "HudCache")
    rebuilt = _report(fresh_db, legacy_config, {})
    assert rebuilt.rates == incremental.rates
    assert rebuilt.decision_ledger == incremental.decision_ledger
    assert rebuilt.draw_matrix == incremental.draw_matrix
