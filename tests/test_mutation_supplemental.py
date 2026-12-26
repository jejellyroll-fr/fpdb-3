"""Synthetic targeted controls for isolated mutation certification."""
from dataclasses import replace
from fpdb_3_legacy.derived_stats_preflop import _record_preflop_flag
from fpdb_3_legacy.draw_evidence import EvidenceState, resolve_hero_draw
from fpdb_3_legacy.research_draw_batch import _BatchDatabase
from tests.test_draw_evidence_source_identity import _context
from tests.test_wave2_preflop import _history, _stats

def test_prior_opportunity_is_not_erased():
    flags = {}
    _record_preflop_flag(flags, "squeeze", True)
    _record_preflop_flag(flags, "squeeze", False)
    assert flags["squeeze"] is True

def test_small_positive_raise_remains_opportunity():
    player = _stats(_history("0.35", "folds")).handsplayers["Big"]
    assert player["street0_3BChance"] is True
    assert player["street0_SqueezeChance"] is True

def test_source_must_precede_decision():
    ctx = _context(0, 2, collision=False, facing=None)
    hero, opponent = ctx.draw_observations
    ctx.draw_observations = (replace(hero, source_action_no=ctx.action_no), opponent)
    assert resolve_hero_draw(ctx).state != EvidenceState.KNOWN

def test_boolean_is_not_a_draw_count():
    ctx = _context(0, 2, collision=False, facing=None)
    hero, opponent = ctx.draw_observations
    ctx.draw_observations = (replace(hero, cards_drawn=False), opponent)
    assert resolve_hero_draw(ctx).state != EvidenceState.KNOWN

def test_prior_round_cannot_supply_current_draw():
    ctx = _context(0, 2, collision=False, facing=None)
    hero, opponent = ctx.draw_observations
    ctx.draw_observations = (replace(hero, draw_number=1), opponent)
    assert resolve_hero_draw(ctx).state != EvidenceState.KNOWN

def test_missing_count_does_not_become_pat():
    ctx = _context(0, 2, collision=False, facing=None)
    hero, opponent = ctx.draw_observations
    ctx.draw_observations = (replace(hero, cards_drawn=None, explicit_pat=False, reported_num_discarded=None), opponent)
    assert resolve_hero_draw(ctx).count is None

def test_actor_must_match_source():
    ctx = _context(0, 2, collision=False, facing=None)
    hero, opponent = ctx.draw_observations
    ctx.draw_observations = (replace(hero, player_id="Other"),)
    assert resolve_hero_draw(ctx).state != EvidenceState.KNOWN

def test_persisted_batch_preserves_order_and_hand_keys():
    batch = _BatchDatabase.__new__(_BatchDatabase)
    batch._buffers = {"handActions": ((), {1: [(1,), (2,)], 2: [(3,)]})}
    assert batch.rows_for("handActions", 1)[1] == [(1,), (2,)]
    assert batch.rows_for("handActions", 2)[1] == [(3,)]

def test_small_positive_raise_is_an_aggression_opportunity():
    player = _stats(_history("0.35", "folds")).handsplayers["Big"]
    assert player["street0AggrChance"] is True

def test_postgres_optional_fallback_preserves_transaction():
    from types import SimpleNamespace
    import pytest
    from fpdb_3_legacy.research_draw_batch import _BatchCursor

    class Cursor:
        aborted = False
        def execute(self, sql, params=()):
            if sql.startswith("ROLLBACK TO"):
                self.aborted = False
            elif sql == "SELECT optional":
                self.aborted = True
                raise RuntimeError("missing optional table")
        def close(self):
            pass

    cursor = Cursor()
    owner = SimpleNamespace(source=SimpleNamespace(backend=3, get_cursor=lambda: cursor))
    batch_cursor = _BatchCursor(owner)
    batch_cursor._cursor = cursor
    with pytest.raises(RuntimeError, match="missing optional table"):
        batch_cursor._execute_original("SELECT optional", (), "get_hands_showdown")
    assert cursor.aborted is False

def test_all_in_call_never_creates_unknown_raise_chance(monkeypatch):
    from fpdb_3_legacy import derived_stats_preflop
    monkeypatch.setattr(derived_stats_preflop, "_preflop_raise_is_open", lambda *args: None)
    player = _stats(_history("0.20", "calls")).handsplayers["Big"]
    assert player["street0_3BChance"] is False
    assert player["street0_SqueezeChance"] is False

def test_source_index_must_be_strictly_before_decision():
    from fpdb_3_legacy.draw_evidence import _source_precedes_decision
    assert _source_precedes_decision(19, 20) is True
    assert _source_precedes_decision(20, 20) is False
    assert _source_precedes_decision(21, 20) is False

"""Synthetic targeted controls for isolated mutation certification."""
from tests.test_issue_1450_five_bet_level import history, parse

def test_opener_four_bet_is_not_cold():
    text = history(
        "Co: raises $1 to $2\nBtn: folds\nUncalled bet ($1) returned to Co\nCo collected $2.15 from pot",
        "Seat 1: Co collected ($2.15)\nSeat 2: Btn folded before Flop\n"
        "Seat 3: Small folded before Flop\nSeat 4: Big folded before Flop", "2.15",
    ).replace("Small: raises $1 to $2", "Small: folds")
    players = parse(text)
    assert players["Co"]["street0_4BChance"] is True
    assert players["Co"]["street0_4BDone"] is True
    assert players["Co"].get("street0_C4BDone", False) is False
