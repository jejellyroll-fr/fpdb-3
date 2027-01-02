"""Observed HUD counts and separately supplied choice evidence on synthetic hands."""

import os
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from fpdb_3_legacy.analytics_rebuild import AnalyticsRebuilder
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.draw_choice_origin import (
    ChoiceEvidence,
    ChoiceKind,
    DrawObservationScope,
    resolve_draw_choice,
    summarize_voluntary_pat,
)
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.hud_analytics_stats import AnalyticsStatBinding, AnalyticsStatProvider, PlayerScope
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.player_situations import decision_contexts
from tests.helpers.analytics_golden import build_config
from tests.test_stars_draw_replacement_storage_1614 import _history

ROOT = Path(__file__).resolve().parents[1]


def _check(db, config):
    cursor = db.get_cursor()
    try:
        cursor.execute("SELECT id FROM Hands ORDER BY siteHandNo")
        hand_ids = [row[0] for row in cursor.fetchall()]
    finally:
        cursor.close()
    assert len(hand_ids) == 4
    choices = []
    for hand_id, kind in zip(hand_ids, (ChoiceKind.MANUAL, ChoiceKind.AUTO_PAT, None, ChoiceKind.MANUAL), strict=True):
        hand = hand_factory(hand_id, config, db)
        hand.stats.getStats(hand)
        contexts = decision_contexts(hand, hand.stats.getHandsPlayers(), hand.stats.getHandsActions())
        context = next(c for c in contexts if c.player_id == "Hero" and c.draw_number == 1)
        scope = DrawObservationScope(hand_id, context.variant, context.draw_observations, round_reached=True)
        observation = next(o for o in scope.observations if o.player_id == "Hero" and o.draw_number == 1)
        evidence = (
            ()
            if kind is None
            else (ChoiceEvidence(hand_id, "Hero", 1, observation.source_action_no, kind, "synthetic-v1"),)
        )
        choices.append(
            resolve_draw_choice(
                hand_id=hand_id,
                player_id="Hero",
                draw_number=1,
                variant=context.variant,
                observations=scope,
                evidence=evidence,
            )
        )
    assert [choice.cards_drawn for choice in choices] == [0, 0, 0, 2]
    counts = summarize_voluntary_pat(choices)
    assert (counts.numerator, counts.denominator, counts.automatic, counts.unknown) == (1, 2, 1, 1)
    provider = AnalyticsStatProvider(use_aggregate_cache=False)
    hud = provider.compute(db, AnalyticsStatBinding("pat_1", "pat_1"), PlayerScope(alias="Hero"))
    assert hud.available and (hud.numerator, hud.sample) == (3, 4)
    return choices


@pytest.mark.parametrize("backend", ["sqlite", *filter(None, os.environ.get("FPDB_ADMISSION_ENGINES", "").split(","))])
def test_observed_hud_and_optional_evidence_survive_rebuild(tmp_path, backend):
    if backend not in {"sqlite", "postgresql", "mariadb", "mysql"}:
        pytest.fail("Unsupported disposable backend")
    with ExitStack() as stack:
        config = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
        if backend != "sqlite":
            from tools.wave9_database_parity import _server

            folder = stack.enter_context(
                TemporaryDirectory(prefix="fpdb-draw-hud-", dir="/tmp" if os.name == "posix" else None)
            )
            config.get_db_parameters().update(
                stack.enter_context(_server(backend, Path(folder), os.environ.get("FPDB_ADMISSION_MYSQL_BINARY")))
            )
        db = Database(config)
        stack.callback(db.disconnect)
        db.recreate_tables()
        importer = Importer(None, {"testData": False, "threads": 1}, config)
        importer.database.disconnect()
        importer.database = db
        declaration = SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)
        for index in range(4):
            source = tmp_path / f"synthetic-{index}.txt"
            text = _history(True).replace("991000001614", str(991000001614 + index))
            if index < 3:
                text = text.replace(
                    "Hero: discards 2 cards [5h 8s]\nDealt to Hero [Ac Jd Kc] [2h 7s]", "Hero: stands pat"
                )
                text = text.replace("Hero: shows [Ac Jd Kc 2h 7s]", "Hero: shows [Ac Jd 5h 8s Kc]")
            source.write_text(text, encoding="utf-8")
            assert importer.addImportFile(str(source), source_declaration=declaration)
            assert importer.runImport()[0] == 1
        db.commit()
        baseline = _check(db, config)
        result = AnalyticsRebuilder(db, config).run(["situations"])
        assert (result.rebuilt, result.failed) == (4, 0)
        db.commit()
        reopened = Database(config)
        try:
            assert _check(reopened, config) == baseline
        finally:
            reopened.disconnect()
