"""Research draw projection from native and persisted hand action rows."""

from __future__ import annotations

import shutil
from decimal import Decimal
from pathlib import Path

from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from fpdb_3_legacy.research_draw_advantage import (
    DrawRuleProfile,
    analyze_draw_advantage_hands,
    run_draw_advantage_research,
)

FIXTURE = Path(__file__).parent / "fixtures/hands/pokerstars/draw/5card_draw.txt"


def _profile(_hand):
    # Explicit test evidence only; production callers must supply a versioned
    # rule source before betting rights can enter a denominator.
    return DrawRuleProfile("native-fixture-cap-v1", {0: Decimal("1"), 1: Decimal("1")}, 4)


def _rate(report, metric):
    return next(rate for rate in report.rates if rate.metric == metric and rate.variant == "fivedraw")


def test_native_fixture_without_cap_profile_keeps_unknown_not_zero(legacy_config) -> None:
    hand = PokerStars(config=legacy_config, in_path=str(FIXTURE), autostart=True).getProcessedHands()[0]

    report = analyze_draw_advantage_hands({1: hand})

    advantage = _rate(report, "bet_draw_advantage")
    disadvantage = _rate(report, "bet_draw_disadvantage")
    assert advantage.state == disadvantage.state == "unknown"
    assert advantage.rate is disadvantage.rate is None
    assert advantage.denominator == disadvantage.denominator == 0
    assert advantage.unknown == disadvantage.unknown == 2
    assert report.coverage["hands_without_rule_profile"] == 1


def test_native_fixture_uses_explicit_profile_and_keeps_conditional_ledger(legacy_config) -> None:
    hand = PokerStars(config=legacy_config, in_path=str(FIXTURE), autostart=True).getProcessedHands()[0]

    report = analyze_draw_advantage_hands({1: hand}, rule_profile_for_hand=_profile)

    assert _rate(report, "bet_draw_advantage").as_dict() == {
        "variant": "fivedraw",
        "metric": "bet_draw_advantage",
        "state": "ok",
        "rate": 1.0,
        "numerator": 1,
        "denominator": 1,
        "unknown": 0,
        # A pre-draw betting decision in the same hand has no draw-comparison
        # scope and remains unsupported; the post-draw PAT decision is 1/1.
        "unsupported": 1,
    }
    assert (_rate(report, "bet_draw_disadvantage").numerator, _rate(report, "bet_draw_disadvantage").denominator) == (0, 1)
    assert report.coverage["rule_versions"] == ["native-fixture-cap-v1"]


def test_missing_native_draw_event_is_counted_unknown(tmp_path, legacy_config) -> None:
    incomplete = tmp_path / "missing_draw_event.txt"
    incomplete.write_text(FIXTURE.read_text().replace("Player2: discards 3 cards\n", ""))
    hand = PokerStars(config=legacy_config, in_path=str(incomplete), autostart=True).getProcessedHands()[0]

    report = analyze_draw_advantage_hands({1: hand}, rule_profile_for_hand=_profile)

    assert _rate(report, "bet_draw_advantage").denominator == 0
    assert _rate(report, "bet_draw_advantage").unknown == 2
    assert _rate(report, "bet_draw_advantage").rate is None


def test_database_research_adapter_reconstructs_imported_action_rows(
    importer, fresh_db, legacy_config, tmp_path
) -> None:
    copy = tmp_path / FIXTURE.name
    shutil.copy(FIXTURE, copy)
    importer.addImportFile(str(copy), "PokerStars")
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands")
    (hand_id,) = cursor.fetchone()

    report = run_draw_advantage_research(
        fresh_db,
        {},
        load_hand=lambda selected: hand_factory(selected, legacy_config, fresh_db),
        rule_profile_for_hand=_profile,
    )

    assert report.coverage["candidate_hands"] == report.coverage["loaded_hands"] == 1
    assert report.coverage["draw_hands"] == 1
    assert report.rates, report.as_dict()
    assert _rate(report, "bet_draw_advantage").denominator == 1, report.as_dict()
    assert _rate(report, "bet_draw_advantage").numerator == 1
    assert hand_id > 0

    unprofiled = run_draw_advantage_research(
        fresh_db,
        {},
        load_hand=lambda selected: hand_factory(selected, legacy_config, fresh_db),
    )
    assert _rate(unprofiled, "bet_draw_advantage").state == "unknown"
    assert _rate(unprofiled, "bet_draw_advantage").rate is None
    assert _rate(unprofiled, "bet_draw_advantage").denominator == 0
    assert _rate(unprofiled, "bet_draw_advantage").unknown == 2
