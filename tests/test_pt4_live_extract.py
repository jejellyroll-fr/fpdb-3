"""Mocked tests for the guarded, bounded live PT4 extraction contract."""

from __future__ import annotations

import csv
import json
import os
import stat
from contextlib import nullcontext
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.pt4_adapter import Pt4Config, live_extract
from tools import pt4_fresh_export, pt4_live_pipeline
from tools.pt4_live_pipeline import PipelineExitError, run_live


class FakeCursor:
    def __init__(self, conn):
        self.conn = conn
        self.rows = []
        self.description = []

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def execute(self, query, params=()):
        self.conn.statements.append((query, params))
        if query.startswith("SHOW transaction_read_only"):
            self.rows = [(self.conn.tx_gate,)]
        elif query.startswith("SHOW default_transaction_read_only"):
            self.rows = [(self.conn.default_gate,)]
        elif "information_schema.columns" in query:
            table = params[0]
            self.rows = [(name,) for name in sorted(self.conn.columns[table])]
        elif query.startswith("SELECT DISTINCT site_name"):
            self.rows = [(site,) for site in self.conn.known_sites]
        elif query.startswith("SELECT h.id_hand, md5"):
            self.rows = [(hand_id, f"{hand_id:032x}") for hand_id in self.conn.selected_ids]
        elif query.startswith("SELECT h.id_hand, site.site_name"):
            self.rows = list(self.conn.histories)
        elif query.startswith('SELECT s."id_hand"'):
            self.rows = list(self.conn.reference_rows)

    def fetchone(self):
        return self.rows.pop(0) if self.rows else None

    def fetchall(self):
        return list(self.rows)


class FakeConn:  # pylint: disable=too-many-instance-attributes
    def __init__(self, *, tx_gate="on", default_gate="on", duplicate_reference=False, selected_ids=(10,)):
        self.tx_gate = tx_gate
        self.default_gate = default_gate
        self.closed = False
        self.statements = []
        self.selected_ids = list(selected_ids)
        self.known_sites = ("PokerStars",)
        self.columns = {
            "cash_hand_summary": {"id_hand", "hand_no", "date_played", "id_site"},
            "cash_hand_histories": {"id_hand", "history"},
            "lookup_sites": {"id_site", "site_name"},
            "player": {"id_player", "player_name"},
            "cash_hand_player_statistics": {
                "id_hand",
                "id_player",
                "position",
                "cnt_p_raise",
                "cnt_pfr_opp",
                "flg_p_3bet",
                "flg_p_3bet_opp",
            },
        }
        self.histories = [(10, "PokerStars", "masked", "PokerStars Hand #synthetic\nSeat 1: sample (100 in chips)")]
        self.reference_rows = [(10, 4, "BTN", "Player1", True, False)]
        if duplicate_reference:
            self.reference_rows.append((10, 4, "BTN", "Player1", True, False))

    def cursor(self):
        return FakeCursor(self)

    def transaction(self):
        return nullcontext()

    def close(self):
        self.closed = True


def _request(**kwargs):
    values = {"limit": 1, "sites": ("PokerStars",), "metrics": ("3bet",)}
    values.update(kwargs)
    return live_extract.LiveExtractRequest(**values)


def test_request_validation_fails_closed_for_unsupported_or_unbounded_filters() -> None:
    with pytest.raises(ValueError, match="limit"):
        _request(limit=0).validate()
    with pytest.raises(ValueError, match="unsupported metrics"):
        _request(metrics=("private_metric",)).validate()
    with pytest.raises(ValueError, match="variant/stakes"):
        _request(stakes="NL50").validate()
    with pytest.raises(ValueError, match="resume"):
        _request(resume=True).validate()


def test_invalid_live_options_fail_before_terminal_or_output_setup(tmp_path) -> None:
    output_dir = tmp_path / "not-created"

    with pytest.raises(PipelineExitError, match="variant/stakes"):
        run_live(
            output_dir,
            limit=1,
            sites=("PokerStars",),
            variant="holdem",
            stakes=None,
            date_from=None,
            date_to=None,
            seed=0,
            metrics=("pfr",),
        )

    assert not output_dir.exists()


def test_live_cli_prompts_interactively_and_does_not_persist_password(tmp_path, monkeypatch, capsys) -> None:
    password = "synthetic-only-password"
    prompts = []
    received = []

    class InteractiveInput:
        @staticmethod
        def isatty():
            return True

    class StopBeforeDatabase(Exception):
        pass

    def fake_extract(config, _request, _output):
        received.append(config.password)
        raise StopBeforeDatabase

    monkeypatch.setattr(pt4_live_pipeline.sys, "stdin", InteractiveInput())
    monkeypatch.setattr(pt4_live_pipeline, "getpass", lambda prompt: prompts.append(prompt) or password)
    monkeypatch.setattr(live_extract, "extract_live_bundle", fake_extract)
    monkeypatch.setattr(pt4_fresh_export, "_ensure_private_dir", lambda *_args: None)

    with pytest.raises(StopBeforeDatabase):
        run_live(
            tmp_path / "private-run",
            limit=1,
            sites=("PokerStars",),
            variant=None,
            stakes=None,
            date_from=None,
            date_to=None,
            seed=0,
            metrics=("3bet",),
        )

    assert prompts == ["PokerTracker 4 PostgreSQL password: "]
    assert received == [password]
    captured = capsys.readouterr()
    assert password not in captured.out + captured.err
    assert all(
        password.encode() not in path.read_bytes() for path in (tmp_path / "private-run").rglob("*") if path.is_file()
    )


@pytest.mark.parametrize(("tx_gate", "default_gate"), [("off", "on"), ("on", "off")])
def test_live_extraction_refuses_either_non_read_only_gate(tmp_path, monkeypatch, tx_gate, default_gate) -> None:
    conn = FakeConn(tx_gate=tx_gate, default_gate=default_gate)
    monkeypatch.setattr(live_extract, "connect_pt4", lambda _config: conn)

    with pytest.raises(RuntimeError, match="read-only gate failed"):
        live_extract.extract_live_bundle(Pt4Config(), _request(), tmp_path / "private")

    assert conn.closed
    assert sum(query.startswith("SHOW ") for query, _params in conn.statements) == 2
    assert not list((tmp_path / "private").iterdir())


def test_schema_failure_closes_without_exporting_rows(tmp_path, monkeypatch) -> None:
    conn = FakeConn()
    conn.columns["cash_hand_player_statistics"].discard("id_player")
    monkeypatch.setattr(live_extract, "connect_pt4", lambda _config: conn)

    with pytest.raises(RuntimeError, match="schema does not support"):
        live_extract.extract_live_bundle(Pt4Config(), _request(), tmp_path / "private")

    assert conn.closed
    assert not list((tmp_path / "private").iterdir())
    assert not any("SELECT h.id_hand FROM" in query for query, _params in conn.statements)


def test_bundle_uses_one_selected_population_and_writes_private_provenance(tmp_path, monkeypatch) -> None:
    conn = FakeConn()
    monkeypatch.setattr(live_extract, "connect_pt4", lambda _config: conn)
    monkeypatch.setattr(live_extract, "_installed_pt4_definitions", lambda: ("a" * 64, "4.19.1"))
    out = tmp_path / "private-run"

    result = live_extract.extract_live_bundle(Pt4Config(), _request(), out)

    assert result.source_mode == "live_pt4"
    assert result.selected_hand_count == result.pt4_player_row_count == 1
    assert result.transaction_read_only == result.default_transaction_read_only == "on"
    assert result.pt4_version == "4.19.1"
    assert result.definition_fingerprint == "a" * 64
    assert conn.closed
    if os.name != "nt":  # on Windows the run directory's ACL protects it, not mode bits
        assert stat.S_IMODE(out.stat().st_mode) == 0o700
    assert [query for query, _params in conn.statements[:2]] == [
        "SHOW transaction_read_only;",
        "SHOW default_transaction_read_only;",
    ]
    assert any(
        "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY" in query for query, _params in conn.statements
    )
    with Path(result.histories_path).open(encoding="utf-8", newline="") as handle:
        history = next(csv.DictReader(handle))
    assert history["hand_no"] == "masked"
    assert "synthetic" in history["history"]
    with Path(result.reference_rows_path).open(encoding="utf-8", newline="") as handle:
        reference = next(csv.DictReader(handle))
    assert reference["player_name"] == "Player1"
    manifest = json.loads(Path(result.manifest_path).read_text(encoding="utf-8"))
    assert manifest["source_mode"] == "live_pt4"
    assert "pt4_hand_id" not in manifest
    assert "player_name" not in manifest


def test_duplicate_player_hand_keys_fail_closed(tmp_path, monkeypatch) -> None:
    conn = FakeConn(duplicate_reference=True)
    monkeypatch.setattr(live_extract, "connect_pt4", lambda _config: conn)

    with pytest.raises(RuntimeError, match="duplicate player-hand"):
        live_extract.extract_live_bundle(Pt4Config(), _request(), tmp_path / "private")

    assert conn.closed


def test_empty_selection_fails_closed(tmp_path, monkeypatch) -> None:
    conn = FakeConn(selected_ids=())
    monkeypatch.setattr(live_extract, "connect_pt4", lambda _config: conn)

    with pytest.raises(RuntimeError, match="no supported histories"):
        live_extract.extract_live_bundle(Pt4Config(), _request(), tmp_path / "private")

    assert conn.closed


def test_large_deterministic_selection_uses_one_population_query() -> None:
    conn = FakeConn(selected_ids=range(100_000))
    request = _request(limit=100_000)

    selected = live_extract._select_hand_ids(conn.cursor(), request, ("PokerStars",))

    selection_queries = [query for query, _params in conn.statements if query.startswith("SELECT h.id_hand, md5")]
    assert len(selected) == 100_000
    assert len(selection_queries) == 1


def test_unsupported_requested_room_is_reported_without_mixing_populations(tmp_path, monkeypatch) -> None:
    conn = FakeConn()
    monkeypatch.setattr(live_extract, "connect_pt4", lambda _config: conn)
    monkeypatch.setattr(live_extract, "_installed_pt4_definitions", lambda: (None, None))

    result = live_extract.extract_live_bundle(
        Pt4Config(), _request(sites=("PokerStars", "Unknown Room")), tmp_path / "private"
    )

    assert result.unsupported_rooms == ("Unknown Room",)
    manifest = json.loads(Path(result.manifest_path).read_text(encoding="utf-8"))
    assert manifest["unsupported_rooms"] == ["Unknown Room"]


def test_pfr_does_not_require_derived_counter_as_physical_column(tmp_path, monkeypatch) -> None:
    conn = FakeConn()
    conn.columns["cash_hand_player_statistics"].remove("cnt_pfr_opp")
    conn.reference_rows = [(10, 4, "BTN", "Player1", True, False)]
    monkeypatch.setattr(live_extract, "connect_pt4", lambda _config: conn)
    monkeypatch.setattr(live_extract, "_installed_pt4_definitions", lambda: (None, None))

    result = live_extract.extract_live_bundle(Pt4Config(), _request(metrics=("pfr", "3bet")), tmp_path / "private")

    assert result.selected_hand_count == 1
    assert not result.missing_fields
    assert result.unsupported_metrics == ("pfr",)
    manifest = json.loads(Path(result.manifest_path).read_text(encoding="utf-8"))
    assert manifest["optional_missing_fields"] == []
    assert manifest["native_metric_status"] == {"pfr": "unavailable_unverified_action_and_limit_joins"}
    assert "cnt_pfr_opp" not in manifest["optional_missing_fields"]
    assert not any("cnt_pfr_opp" in query for query, _params in conn.statements)


def test_pfr_remains_unsupported_even_if_derived_name_appears_in_schema() -> None:
    projection, unsupported, optional_missing, native_status = live_extract._metric_projection(
        ("pfr",), {"cnt_p_raise", "cnt_pfr_opp"}
    )

    assert not projection
    assert unsupported == ["pfr"]
    assert not optional_missing
    assert native_status["pfr"] == "unavailable_unverified_action_and_limit_joins"


def test_missing_metric_columns_are_recorded_as_unsupported(tmp_path, monkeypatch) -> None:
    conn = FakeConn()
    conn.columns["cash_hand_player_statistics"].remove("flg_p_3bet_opp")
    conn.reference_rows = [(10, 4, "BTN", "Player1")]
    monkeypatch.setattr(live_extract, "connect_pt4", lambda _config: conn)
    monkeypatch.setattr(live_extract, "_installed_pt4_definitions", lambda: (None, None))

    result = live_extract.extract_live_bundle(Pt4Config(), _request(metrics=("3bet",)), tmp_path / "private")

    assert result.unsupported_metrics == ("3bet",)
    manifest = json.loads(Path(result.manifest_path).read_text(encoding="utf-8"))
    assert manifest["unsupported_metrics"] == ["3bet"]
    assert manifest["optional_missing_fields"] == ["flg_p_3bet_opp"]


@pytest.mark.parametrize(
    ("metric", "columns", "status"),
    [
        ("vpip", ("flg_vpip",), "READY_WITH_DOCUMENTED_LIMITATIONS"),
        ("3bet", ("flg_p_3bet", "flg_p_3bet_opp"), "completed"),
    ],
)
def test_live_run_is_completed_only_without_a_native_limit(  # pylint: disable=too-many-locals
    tmp_path, monkeypatch, metric, columns, status
) -> None:
    """VPIP is compared as an event, but its opportunities are not: the run must say so."""
    conn = FakeConn()
    conn.columns["cash_hand_player_statistics"].add("flg_vpip")
    conn.reference_rows = [(10, 4, "BTN", "Player1", *(True for _ in columns))]
    export = {
        "handsplayers_sha256": "h",
        "handsplayers_rows": 1,
        "player_export_path": "players.csv",
        "hudcache_rows": 1,
        "database_sha256": "d",
        "export_sha256": "e",
    }
    reconciled = {"pt4_rows_without_bridge": 0, "fpdb_rows_without_bridge": 0, "pt4_rows": 1, "fpdb_rows": 1}

    def fake_compare(_pt4, _fpdb, output, _format, _metrics):
        output.write_text(json.dumps({"comparisons": [], "join_findings": []}), encoding="utf-8")
        return 0

    monkeypatch.setattr(live_extract, "connect_pt4", lambda _config: conn)
    monkeypatch.setattr(live_extract, "_installed_pt4_definitions", lambda: ("a" * 64, "4.19.1"))
    monkeypatch.setattr(pt4_live_pipeline.sys, "stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(pt4_live_pipeline, "getpass", lambda _prompt: "synthetic-only-password")
    monkeypatch.setattr(pt4_fresh_export, "_ensure_private_dir", lambda *_args: None)
    monkeypatch.setattr(pt4_fresh_export, "materialize_pt4_histories", lambda *_args, **_kw: {"history_count": 1})
    monkeypatch.setattr(pt4_fresh_export, "export_fresh_fpdb", lambda *_args, **_kw: export)
    monkeypatch.setattr(pt4_fresh_export, "build_live_identity_bridge", lambda *_args, **_kw: {})
    monkeypatch.setattr(
        pt4_live_pipeline, "import_disposable", lambda *_args: {"persisted_hands": 1, "foreign_key_violations": 0}
    )
    monkeypatch.setattr(pt4_live_pipeline, "rebuild_disposable_hudcache", lambda _path: None)
    monkeypatch.setattr(pt4_live_pipeline, "reconcile", lambda *_args: reconciled)
    monkeypatch.setattr(pt4_live_pipeline, "compare", fake_compare)

    provenance = run_live(
        tmp_path / "run",
        limit=1,
        sites=("PokerStars",),
        variant=None,
        stakes=None,
        date_from=None,
        date_to=None,
        seed=0,
        metrics=(metric,),
    )

    comparison = json.loads((tmp_path / "run" / "comparison.json").read_text(encoding="utf-8"))
    assert provenance["comparison_status"] == comparison["status"] == status
    assert provenance["native_metric_status"] == comparison["native_metric_status"]
    assert set(provenance["native_metric_status"]) == ({metric} if metric == "vpip" else set())
    assert len(comparison["metrics_compared"]) == 1, "the event is still compared"


def _native_plan_fixture():
    # Test-only mock of Agent2's supported resolver result.
    vpip = SimpleNamespace(
        status=SimpleNamespace(value="supported"),
        physical_inputs=(
            "cash_hand_player_statistics.flg_vpip",
            "cash_hand_summary.cnt_players_f",
            "id_hand",
            "lookup_actions_p.action",
        ),
    )
    pfr = SimpleNamespace(
        status=SimpleNamespace(value="supported"),
        physical_inputs=(
            "action",
            "amt_ante",
            "amt_before",
            "amt_blind",
            "amt_p_raise_facing",
            "cash_limit.amt_bb",
            "cnt_p_face_limpers",
            "cnt_p_raise",
            "flg_p_3bet_opp",
            "flg_p_4bet_opp",
            "flg_p_open_opp",
        ),
    )
    return (vpip, pfr)


def test_native_projection_plans_only_resolver_leaves_at_player_hand_grain() -> None:
    plan = live_extract._native_projection_plan(_native_plan_fixture())

    assert "cnt_pfr_opp" not in plan.physical_inputs
    assert "cash_limit.amt_bb" in plan.physical_inputs
    assert "lookup_actions_p.action" in plan.physical_inputs


def test_native_pfr_opportunity_uses_only_whitelisted_python_predicate() -> None:
    component = SimpleNamespace(
        evaluator_key="pfr_opportunity",
        physical_inputs=(
            "cash_hand_player_statistics.amt_ante",
            "cash_hand_player_statistics.amt_before",
            "cash_hand_player_statistics.amt_blind",
            "cash_hand_player_statistics.amt_p_raise_facing",
            "cash_limit.amt_bb",
            "cash_hand_player_statistics.cnt_p_face_limpers",
            "cash_hand_player_statistics.flg_p_3bet_opp",
            "cash_hand_player_statistics.flg_p_4bet_opp",
            "cash_hand_player_statistics.flg_p_open_opp",
            "lookup_actions_p.action",
        ),
    )
    leaves = {
        "lookup_actions_p.action": "r",
        "cash_hand_player_statistics.amt_ante": 1,
        "cash_hand_player_statistics.amt_before": 12,
        "cash_hand_player_statistics.amt_blind": 1,
        "cash_hand_player_statistics.amt_p_raise_facing": 0,
        "cash_limit.amt_bb": 2,
        "cash_hand_player_statistics.cnt_p_face_limpers": 0,
        "cash_hand_player_statistics.flg_p_open_opp": True,
        "cash_hand_player_statistics.flg_p_3bet_opp": False,
        "cash_hand_player_statistics.flg_p_4bet_opp": False,
    }

    assert live_extract.evaluate_native_component(component, leaves) == 1
    assert live_extract.evaluate_native_component(component, {**leaves, "lookup_actions_p.action": "c"}) == 1
    assert live_extract.evaluate_native_component(component, {**leaves, "lookup_actions_p.action": "cc"}) == 1
    assert live_extract.evaluate_native_component(component, {**leaves, "lookup_actions_p.action": ""}) == 0
    assert (
        live_extract.evaluate_native_component(
            component, {**leaves, "lookup_actions_p.action": "c", "cash_hand_player_statistics.flg_p_open_opp": False}
        )
        == 0
    )


def test_native_leaf_lookup_distinguishes_missing_from_sql_null() -> None:
    with pytest.raises(KeyError, match="missing native leaf"):
        live_extract._native_leaf_value({}, "lookup_actions_p.action")

    assert live_extract._native_leaf_value({"lookup_actions_p.action": None}, "lookup_actions_p.action") is None


def test_native_leaf_lookup_never_substitutes_another_qualified_table() -> None:
    row = {"tourney_blinds.amt_bb": 2}

    with pytest.raises(KeyError, match="cash_limit.amt_bb"):
        live_extract._native_leaf_value(row, "cash_limit.amt_bb")


def test_native_pfr_action_null_is_unavailable_not_empty_action() -> None:
    component = SimpleNamespace(
        evaluator_key="pfr_opportunity",
        physical_inputs=("cash_limit.amt_bb",),
    )

    with pytest.raises(ValueError, match="action is SQL NULL"):
        live_extract.evaluate_native_component(component, {"lookup_actions_p.action": None})


@pytest.mark.parametrize("value", ["0", "1", "false", "true", None, 2, -1, 0.5])
def test_native_boolean_sum_rejects_unreviewed_values(value) -> None:
    component = SimpleNamespace(
        evaluator_key="boolean_sum",
        physical_inputs=("cash_hand_player_statistics.flg_vpip",),
    )

    with pytest.raises((TypeError, ValueError)):
        live_extract.evaluate_native_component(component, {"cash_hand_player_statistics.flg_vpip": value})


@pytest.mark.parametrize(
    ("value", "expected"), [(False, 0), (True, 1), (0, 0), (1, 1), (Decimal("0"), 0), (Decimal("1"), 1)]
)
def test_native_boolean_sum_accepts_only_reviewed_boolean_or_zero_one(value, expected) -> None:
    component = SimpleNamespace(
        evaluator_key="boolean_sum",
        physical_inputs=("cash_hand_player_statistics.flg_vpip",),
    )

    assert (
        live_extract.evaluate_native_component(component, {"cash_hand_player_statistics.flg_vpip": value}) == expected
    )


def test_native_numeric_components_reject_strings_and_null() -> None:
    component = SimpleNamespace(
        evaluator_key="positive_raise_count",
        physical_inputs=("cash_hand_player_statistics.cnt_p_raise",),
    )

    for value, error in (("3", TypeError), (None, ValueError)):
        with pytest.raises(error):
            live_extract.evaluate_native_component(component, {"cash_hand_player_statistics.cnt_p_raise": value})


def test_native_evaluators_accept_qualified_resolver_leaf_names() -> None:
    hand_count = SimpleNamespace(
        evaluator_key="positive_hand_id_count",
        physical_inputs=("cash_hand_player_statistics.id_hand",),
    )
    walk_count = SimpleNamespace(
        evaluator_key="cash_walk_count",
        physical_inputs=("cash_hand_summary.cnt_players_f", "lookup_actions_p.action"),
    )
    pfr_opp = SimpleNamespace(
        evaluator_key="pfr_opportunity",
        physical_inputs=(
            "cash_hand_player_statistics.amt_ante",
            "cash_hand_player_statistics.amt_before",
            "cash_hand_player_statistics.amt_blind",
            "cash_hand_player_statistics.amt_p_raise_facing",
            "cash_limit.amt_bb",
            "cash_hand_player_statistics.cnt_p_face_limpers",
            "cash_hand_player_statistics.flg_p_3bet_opp",
            "cash_hand_player_statistics.flg_p_4bet_opp",
            "cash_hand_player_statistics.flg_p_open_opp",
            "lookup_actions_p.action",
        ),
    )
    qualified = {
        "cash_hand_player_statistics.id_hand": 7,
        "cash_hand_summary.cnt_players_f": 5,
        "lookup_actions_p.action": "",
        "cash_hand_player_statistics.amt_ante": 1,
        "cash_hand_player_statistics.amt_before": 12,
        "cash_hand_player_statistics.amt_blind": 1,
        "cash_hand_player_statistics.amt_p_raise_facing": 0,
        "cash_limit.amt_bb": 2,
        "cash_hand_player_statistics.cnt_p_face_limpers": 0,
        "cash_hand_player_statistics.flg_p_3bet_opp": False,
        "cash_hand_player_statistics.flg_p_4bet_opp": False,
        "cash_hand_player_statistics.flg_p_open_opp": True,
    }

    assert live_extract.evaluate_native_component(hand_count, qualified) == 1
    assert live_extract.evaluate_native_component(walk_count, qualified) == 0
    assert live_extract.evaluate_native_component(pfr_opp, {**qualified, "lookup_actions_p.action": "r"}) == 1


def test_native_projection_fetch_fails_before_sql_without_reviewed_joins() -> None:
    resolved = _native_plan_fixture()

    with pytest.raises(RuntimeError, match="action and limit join bindings are reviewed"):
        live_extract.fetch_native_projection_rows(resolved, (10,))
