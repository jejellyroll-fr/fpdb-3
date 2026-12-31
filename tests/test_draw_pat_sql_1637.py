"""Verify the optional PAT contract against independently scoped synthetic evidence."""

import os
import shutil
import tempfile
from dataclasses import replace
from pathlib import Path

import pytest

from fpdb_3_legacy.analytics_query import Query, run_decision_ids, run_query
from fpdb_3_legacy.analytics_rebuild import AnalyticsRebuilder
from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.draw_choice_origin import (
    VOLUNTARY_PAT_LABELS,
    ChoiceEvidence,
    ChoiceKind,
    DrawObservationScope,
    resolve_draw_choice,
    summarize_voluntary_pat,
)
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.hud_analytics_stats import AnalyticsStatBinding, AnalyticsStatProvider, PlayerScope
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.player_situations import decision_contexts
from fpdb_3_legacy.research_draw_advantage import run_draw_advantage_research
from fpdb_3_legacy.research_draw_stream import open_draw_research
from tests.helpers.declared_history import add_declared_fixture
from tools.wave9_database_parity import _print_versions, _server


def _read_choices(db, config):
    cursor = db.get_cursor()
    cursor.execute("SELECT id, siteHandNo FROM Hands ORDER BY siteHandNo")
    hands = cursor.fetchall()
    cursor.close()
    assert len(hands) == 4
    inputs = []
    for index, (hand_id, _site_id) in enumerate(hands):
        hand = hand_factory(hand_id, config, db)
        # Older hand factories can return a missing seat position.
        for player in hand.players:
            if player[4] is None or str(player[4]).lower() == "none":
                player[4] = "0"
        hand.stats.getStats(hand)
        contexts = decision_contexts(hand, hand.stats.getHandsPlayers(), hand.stats.getHandsActions())
        player = "Player1"
        context = next(
            c for c in contexts if c.player_id == player and c.draw_number == 1 and c.cards_drawn is not None
        )
        assert context.variant == "fivedraw"
        assert context.cards_drawn == (0 if index < 3 else 2)
        scope = DrawObservationScope(hand_id, context.variant, context.draw_observations, round_reached=True)
        observation = next(o for o in scope.observations if o.player_id == player and o.draw_number == 1)
        # The fixture posts twice, then raises and calls before Player1's draw.
        assert observation.source_action_no == 5
        inputs.append((hand_id, player, scope, 5))
    return inputs


def _assert_research_population(report):
    site_ids = range(992000000001, 992000000005)
    decisions = {(r["site_hand_id"], r["player_id"], r["draw_number"], r["action_no"], r["action_type"])
                 for r in report.decision_ledger}
    assert decisions == {(hand, player, 1, action, kind) for hand in site_ids
                         for player, action, kind in (("Player2", 7, "checks"), ("Player1", 8, "bets"),
                                                    ("Player2", 9, "calls"))}
    assert {r["rule_version"] for r in report.decision_ledger} == {"UNKNOWN"}
    fold = next(r for r in report.rates if r.metric == "fold_vs_pat")
    assert (fold.rule_version, fold.numerator, fold.denominator) == ("UNKNOWN", 0, 3)
    assert {(r["position"], r["decision_count"], r["pairwise_cell_counts"]["hero_fewer"],
             r["pairwise_cell_counts"]["hero_more"]) for r in report.draw_matrix} == {(-2, 8, 2, 6), (-1, 4, 3, 1)}
    # Five-card draw has no next round, so none of these PATs can be broken.
    assert {(r["site_hand_id"], r["player_id"], r["source_action_no"], r["outcome"])
            for r in report.transition_ledger} == {
        *((hand, "Player1", 5, "terminal") for hand in list(site_ids)[:3]),
        (992000000004, "Player2", 6, "terminal"),
    }


def _check(db, config):
    inputs = _read_choices(db, config)
    original = run_draw_advantage_research(db, {})
    _assert_research_population(original)
    with open_draw_research(db, {}, batch_size=1) as snapshot:
        assert snapshot.materialize() == original

    def choices(first_kind, *, all_unknown=False):
        result = []
        for i, (hand_id, player, scope, action_no) in enumerate(inputs):
            kind = (first_kind, ChoiceKind.AUTO_PAT, None, ChoiceKind.MANUAL)[i]
            evidence = (
                ()
                if kind is None or all_unknown
                else (ChoiceEvidence(hand_id, player, 1, action_no, kind, "synthetic-export-v1"),)
            )
            result.append(
                resolve_draw_choice(
                    hand_id=hand_id,
                    player_id=player,
                    draw_number=1,
                    variant="fivedraw",
                    observations=scope,
                    evidence=evidence,
                )
            )
        return result

    manual = choices(ChoiceKind.MANUAL)
    automatic = choices(ChoiceKind.AUTO_PAT)
    unknown = choices(ChoiceKind.MANUAL, all_unknown=True)
    for result in (manual, automatic, unknown):
        observed = [sum(c.cards_drawn == 0 for c in result), sum(c.cards_drawn is not None for c in result)]
        assert observed == [3, 4]
    filters = {
        "game": ["fivedraw"],
        "player": ["Player1"],
        "draw_number": [1, 1],
        "action_taken": ["discards", "stands pat"],
        "draw_count_known": True,
    }
    query = Query("frequency", filters=filters, numerator={"cards_drawn": [0, 0]})
    scalar = run_query(db, query).rows[0]
    assert (scalar.actions, scalar.opportunities) == (3, 4)
    groups = run_query(db, Query("opportunities", filters=filters, group_by=("cards_drawn",)))
    assert {row.group["cards_drawn"]: row.opportunities for row in groups.rows} == {0: 3, 2: 1}
    assert set(run_decision_ids(db, query)) == {(hid, player, action) for hid, player, _, action in inputs}
    provider = AnalyticsStatProvider(use_aggregate_cache=False)
    hud = provider.compute(db, AnalyticsStatBinding("pat_1", "pat_1"), PlayerScope(alias="Player1"))
    assert hud.available and (hud.numerator, hud.sample) == (3, 4)
    counts = summarize_voluntary_pat(manual)
    assert counts.version == "voluntary-pat-v1"
    assert (counts.numerator, counts.denominator, counts.automatic, counts.unknown) == (1, 2, 1, 1)
    changed = summarize_voluntary_pat(automatic)
    assert (changed.numerator, changed.denominator, changed.automatic, changed.unknown) == (0, 1, 2, 1)
    assert summarize_voluntary_pat(unknown).rate is None
    assert VOLUNTARY_PAT_LABELS == {"en": "Voluntary stand pat", "fr": "Rester volontairement"}
    hand_id, player, scope, action_no = inputs[0]
    wrong = ChoiceEvidence(inputs[1][0], player, 1, action_no, ChoiceKind.MANUAL, "synthetic-export-v1")
    rejected = resolve_draw_choice(
        hand_id=hand_id, player_id=player, draw_number=1, variant="fivedraw", observations=scope, evidence=(wrong,)
    )
    assert rejected.reason == "unknown_origin" and rejected.cards_drawn == 0
    wrong_action = replace(wrong, hand_id=hand_id, source_action_no=action_no + 1)
    rejected_action = resolve_draw_choice(
        hand_id=hand_id, player_id=player, draw_number=1, variant="fivedraw", observations=scope,
        evidence=(wrong_action,),
    )
    assert rejected_action.reason == "conflicting_evidence" and rejected_action.cards_drawn == 0
    missing = replace(scope, observations=tuple(o for o in scope.observations if o.player_id != player))
    absent = resolve_draw_choice(
        hand_id=hand_id, player_id=player, draw_number=1, variant="fivedraw", observations=missing, evidence=(wrong,)
    )
    assert absent.cards_drawn is None and summarize_voluntary_pat((absent,)).denominator == 0
    assert run_draw_advantage_research(db, {}) == original
    return inputs, original


def _check_import_stage(db, count):
    filters = {
        "game": ["fivedraw"],
        "player": ["Player1"],
        "draw_number": [1, 1],
        "action_taken": ["discards", "stands pat"],
        "draw_count_known": True,
    }
    row = run_query(db, Query("frequency", filters=filters, numerator={"cards_drawn": [0, 0]})).rows[0]
    assert (row.actions, row.opportunities) == (min(count, 3), count)
    expected = run_draw_advantage_research(db, {})
    with open_draw_research(db, {}, batch_size=1) as snapshot:
        assert snapshot.materialize() == expected


def _write_hands(root, directory):
    source = (root / "tests/fixtures/hands/pokerstars/draw/5card_draw.txt").read_text()
    source = source.replace("discards 3 cards", "discards 2 cards")
    files = []
    for i in range(4):
        path = directory / f"synthetic-{i}.txt"
        hand = source.replace("4234567890", str(992000000001 + i))
        if i == 3:
            hand = hand.replace("Player1: stands pat", "Player1: discards 2 cards")
            hand = hand.replace("Player2: discards 2 cards", "Player2: stands pat")
        path.write_text(hand)
        files.append(path)
    return files


@pytest.mark.integration
@pytest.mark.parametrize("backend", ["sqlite", "postgresql", "mariadb", "mysql"])
def test_persisted_pat_consumers(tmp_path, backend):
    engines = os.environ.get("FPDB_DRAW_SQL_ENGINES", "sqlite").split(",")
    assert set(engines) <= {"sqlite", "postgresql", "mariadb", "mysql"} and all(engines)
    if backend not in engines:
        pytest.skip("local disposable engine not requested")
    root = Path(__file__).resolve().parents[1]
    # Unix socket paths have a short platform limit, especially on macOS.
    with (
        tempfile.TemporaryDirectory(prefix="fpdb-pat-", dir="/tmp" if os.name == "posix" else None) as server_dir,
        _server(backend, Path(server_dir), os.environ.get("FPDB_DRAW_MYSQL_BINARY")) as params,
    ):
        config_path = tmp_path / "HUD_config.xml"
        shutil.copyfile(root / "HUD_config.xml.example", config_path)
        config = Config(file=str(config_path))
        config.get_db_parameters = lambda: params
        db = Database(config)
        importer = None
        try:
            db.recreate_tables()
            _print_versions(db)
            importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
            importer.database.disconnect()
            importer.database = db
            files = _write_hands(root, tmp_path)
            add_declared_fixture(importer, files[0], "PokerStars", "PokerStars.COM")
            assert importer.runImport()[0] == 1
            db.commit()
            _check_import_stage(db, 1)
            for count, path in enumerate(files[1:], 2):
                add_declared_fixture(importer, path, "PokerStars", "PokerStars.COM")
                assert importer.runImport()[0] == 1
                db.commit()
                _check_import_stage(db, count)
            db.commit()
            baseline = _check(db, config)
            duplicate = tmp_path / "duplicate.txt"
            shutil.copyfile(files[0], duplicate)
            add_declared_fixture(importer, duplicate, "PokerStars", "PokerStars.COM")
            assert importer.runImport()[:2] == (0, 1)
            assert _check(db, config) == baseline
            rebuilt = AnalyticsRebuilder(db, config).run(["situations"])
            assert (rebuilt.rebuilt, rebuilt.failed) == (4, 0)
            db.rebuild_cache(None, None, "HudCache")
            db.commit()
            db.disconnect()
            db = Database(config)
            assert _check(db, config) == baseline
        finally:
            if importer is not None:
                importer.close()
            db.disconnect()
