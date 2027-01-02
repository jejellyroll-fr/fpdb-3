"""Check voluntary PAT scope against real reconstructed triple-draw actions."""

import os
import tempfile
from dataclasses import replace
from pathlib import Path

import pytest

from fpdb_3_legacy.analytics_query import Query, run_decision_ids
from fpdb_3_legacy.analytics_rebuild import AnalyticsRebuilder
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.draw_choice_origin import (
    ChoiceEvidence,
    ChoiceKind,
    ChoiceOrigin,
    DrawObservationScope,
    resolve_draw_choice,
    summarize_voluntary_pat,
)
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.hud_analytics_stats import AnalyticsStatBinding, AnalyticsStatProvider, PlayerScope
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.player_situations import decision_contexts
from fpdb_3_legacy.research_draw_advantage import run_draw_advantage_research
from tests.helpers.declared_history import NATIVE_POKERSTARS
from tests.test_closure_wave1_1565_reconciliation import _triple_with_raise
from tests.test_wave10_backend_parity import _config
from tools.wave9_database_parity import _server

# Read from the synthetic source, including the global source action numbers.
ROUNDS = {
    1: (("Player2", 0, 6), ("Player3", 1, 7), ("Player1", 2, 8)),
    2: (("Player2", 0, 12), ("Player3", 2, 13), ("Player1", 1, 14)),
    3: (("Player2", 2, 20), ("Player3", 1, 21), ("Player1", 0, 22)),
}


def _check(db, config):
    hand = hand_factory(1, config, db)
    hand.stats.getStats(hand)
    contexts = decision_contexts(hand, hand.stats.getHandsPlayers(), hand.stats.getHandsActions())
    context = next(c for c in contexts if c.draw_number == 3)
    scope = DrawObservationScope(1, "27_3draw", context.draw_observations, round_reached=True)
    assert {(o.draw_number, o.player_id, o.cards_drawn, o.source_action_no) for o in scope.observations} == {
        (round_no, player, count, action)
        for round_no, rows in ROUNDS.items() for player, count, action in rows
    }
    report = run_draw_advantage_research(db, {"game": ["27_3draw"]})
    cursor = db.get_cursor()
    cursor.execute(
        "SELECT S.name FROM Hands H JOIN Gametypes G ON G.id = H.gametypeId "
        "JOIN Sites S ON S.id = G.siteId WHERE H.id = 1",
    )
    site = cursor.fetchone()[0]
    cursor.close()
    provider = AnalyticsStatProvider(use_aggregate_cache=False)
    for round_no, rows in ROUNDS.items():
        # HUD cells show observed PAT. Compare each seat and round to the source
        # and the same SQL decisions before applying any optional origin evidence.
        for player, count, action in rows:
            research_counts = {
                cell["hero_count"]
                for matrix in report.draw_matrix if matrix["draw_number"] == round_no
                for cell in matrix["pairwise_cells"] if cell["player_id"] == player
            }
            assert research_counts == {count}
            scope_for_hud = PlayerScope(alias=player, site=site)
            binding = AnalyticsStatBinding(f"pat_{round_no}", f"pat_{round_no}")
            value = provider.compute(db, binding, scope_for_hud)
            assert value.available
            assert (value.numerator, value.sample) == (int(count == 0), 1)
            query = Query(
                "frequency",
                filters={
                    "identity": {site: player}, "game": ["27_3draw"], "draw_number": [round_no, round_no],
                    "action_taken": ["discards", "stands pat"], "draw_count_known": True,
                },
                numerator={"cards_drawn": [0, 0]},
            )
            assert set(run_decision_ids(db, query)) == {(1, player, action)}
            other_site = provider.compute(db, binding, PlayerScope(alias=player, site="Unrelated room"))
            assert not other_site.available
        pat_player, _, pat_action = next(row for row in rows if row[1] == 0)
        draw_player, _, draw_action = next(row for row in rows if row[1] > 0)
        evidence = (
            ChoiceEvidence(1, pat_player, round_no, pat_action, ChoiceKind.MANUAL, "synthetic-v1"),
            ChoiceEvidence(1, draw_player, round_no, draw_action, ChoiceKind.MANUAL, "synthetic-v1"),
        )

        def choices(proof, draw_number=round_no, round_rows=rows):
            return tuple(resolve_draw_choice(hand_id=1, player_id=player, draw_number=draw_number,
                                             variant="27_3draw", observations=scope, evidence=proof)
                         for player, _, _ in round_rows)

        manual = choices(evidence)
        counts = summarize_voluntary_pat(manual)
        assert (counts.numerator, counts.denominator, counts.unknown) == (1, 2, 1)
        automatic = choices((replace(evidence[0], kind=ChoiceKind.AUTO_PAT), evidence[1]))
        counts = summarize_voluntary_pat(automatic)
        assert (counts.numerator, counts.denominator, counts.automatic, counts.unknown) == (0, 1, 1, 1)
        assert [c.cards_drawn for c in manual] == [c.cards_drawn for c in automatic]
        for wrong in (replace(evidence[0], hand_id=2), replace(evidence[0], draw_number=round_no + 1),
                      replace(evidence[0], player_id="Other")):
            rejected = choices((wrong, evidence[1]))
            assert next(c for c in rejected if c.identity.player_id == pat_player).origin == ChoiceOrigin.UNKNOWN
        with pytest.raises(ValueError, match="duplicate draw choice"):
            summarize_voluntary_pat((*manual, manual[0]))
    assert run_draw_advantage_research(db, {"game": ["27_3draw"]}) == report
    return report


def _exercise(tmp_path, config):
    db = Database(config)
    db.recreate_tables()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = db
    try:
        source = tmp_path / "synthetic.txt"
        source.write_text(_triple_with_raise(991000000002), encoding="utf-8")
        importer.addImportFile(str(source), "PokerStars", source_declaration=NATIVE_POKERSTARS)
        assert importer.runImport()[0] == 1
        db.commit()
        baseline = _check(db, config)
        duplicate = tmp_path / "duplicate.txt"
        duplicate.write_bytes(source.read_bytes())
        importer.addImportFile(str(duplicate), "PokerStars", source_declaration=NATIVE_POKERSTARS)
        assert importer.runImport()[:2] == (0, 1)
        rebuilt = AnalyticsRebuilder(db, config).run(["situations"])
        assert (rebuilt.rebuilt, rebuilt.failed) == (1, 0)
        db.commit()
        db.disconnect()
        db = Database(config)
        assert _check(db, config) == baseline
    finally:
        importer.close()
        db.disconnect()


@pytest.mark.integration
@pytest.mark.parametrize("backend", ["sqlite", "postgresql", "mariadb", "mysql"])
def test_round_scoped_causes_survive_reconstruction_without_leaking(tmp_path, backend):
    engines = os.environ.get("FPDB_DRAW_SQL_ENGINES", "sqlite").split(",")
    assert set(engines) <= {"sqlite", "postgresql", "mariadb", "mysql"} and all(engines)
    if backend not in engines:
        pytest.skip("local disposable engine not requested")
    config = _config(tmp_path, "sqlite")
    with (
        tempfile.TemporaryDirectory(prefix="fpdb-pat-round-", dir="/tmp" if os.name == "posix" else None) as directory,
        _server(backend, Path(directory), os.environ.get("FPDB_DRAW_MYSQL_BINARY")) as params,
    ):
        if backend != "sqlite":
            config.get_db_parameters = lambda: params
        _exercise(tmp_path, config)
