"""Mocked tests for the guarded, bounded live PT4 extraction contract."""

from __future__ import annotations

import csv
import json
import os
import stat
from dataclasses import replace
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

    def execute(self, query, params=()):  # noqa: C901
        self.conn.statements.append((query, params))
        show_values = {
            "SHOW transaction_read_only": (self.conn.tx_gate,),
            "SHOW default_transaction_read_only": (self.conn.default_gate,),
            "SHOW transaction_isolation": (self.conn.isolation,),
        }
        show_prefix = next((prefix for prefix in show_values if query.startswith(prefix)), None)
        if show_prefix:
            self.rows = [show_values[show_prefix]]
        elif query.startswith("SELECT pg_backend_pid(), txid_current_snapshot()"):
            self.rows = [(self.conn.backend_pid, self.conn.snapshot_token)]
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
        elif query.startswith("SELECT id_hand, id_player FROM cash_hand_player_statistics"):
            self.rows = self.conn.raw_pairs or [(row[0], row[1]) for row in self.conn.reference_rows]
        elif query.startswith("SELECT stats.id_hand, stats.id_player,"):
            metric = (
                "3bet"
                if "stats.id_player, stats.flg_p_3bet," in query
                else "pfr"
                if "__limit_match" in query
                else "vpip"
            )
            self.rows = list(self.conn.projection_by_metric.get(metric, self.conn.projection_rows))
        elif query.startswith("SELECT count(*), count(DISTINCT (source.id_hand, source.id_player))"):
            self.rows = [(1, 1, 0, 0, 0, 0)]

    def fetchone(self):
        return self.rows.pop(0) if self.rows else None

    def fetchall(self):
        return list(self.rows)


class FakeConn:  # pylint: disable=too-many-instance-attributes
    def __init__(
        self,
        *,
        tx_gate="on",
        default_gate="on",
        duplicate_reference=False,
        selected_ids=(10,),
        projection_rows=(),
        isolation="repeatable read",
    ):
        self.tx_gate = tx_gate
        self.default_gate = default_gate
        self.isolation = isolation
        self.backend_pid = 4242
        self.snapshot_token = "1:4:"
        self.info = SimpleNamespace(transaction_status=2)
        self.transaction_depth = 0
        self.closed = False
        self.statements = []
        self.selected_ids = list(selected_ids)
        self.known_sites = ("PokerStars",)
        self.columns = {
            "cash_hand_summary": {"id_hand", "hand_no", "date_played", "id_site", "cnt_players_f", "id_limit"},
            "cash_hand_histories": {"id_hand", "history"},
            "lookup_sites": {"id_site", "site_name"},
            "lookup_actions": {"id_action", "action"},
            "cash_limit": {"id_limit", "amt_bb", "id_gametype"},
            "tourney_hand_summary": {"id_hand", "id_blinds"},
            "tourney_blinds": {"id_blinds", "amt_bb", "id_gametype"},
            "player": {"id_player", "player_name"},
            "cash_hand_player_statistics": {
                "id_hand",
                "id_player",
                "id_limit",
                "id_action_p",
                "position",
                "flg_vpip",
                "cnt_p_raise",
                "cnt_pfr_opp",
                "flg_p_3bet",
                "flg_p_3bet_opp",
                "amt_ante",
                "amt_before",
                "amt_blind",
                "amt_p_raise_facing",
                "cnt_p_face_limpers",
                "flg_p_4bet_opp",
                "flg_p_open_opp",
                "id_gametype",
            },
            "tourney_hand_player_statistics": {
                "id_hand",
                "id_player",
                "id_blinds",
                "id_action_p",
                "flg_vpip",
                "cnt_p_raise",
                "amt_ante",
                "amt_before",
                "amt_blind",
                "amt_p_raise_facing",
                "cnt_p_face_limpers",
                "flg_p_3bet_opp",
                "flg_p_4bet_opp",
                "flg_p_open_opp",
                "id_gametype",
            },
        }
        self.histories = [(10, "PokerStars", "masked", "PokerStars Hand #synthetic\nSeat 1: sample (100 in chips)")]
        self.reference_rows = [(10, 4, "BTN", "Player1", True, False)]
        self.raw_pairs = None
        self.projection_rows = list(projection_rows)
        self.projection_by_metric = {}
        if duplicate_reference:
            self.reference_rows.append((10, 4, "BTN", "Player1", True, False))

    def cursor(self):
        return FakeCursor(self)

    def transaction(self):
        return _FakeTransaction(self)

    def close(self):
        self.closed = True


class _FakeTransaction:
    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        self.conn.transaction_depth += 1
        self.conn.info.transaction_status = 2
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.conn.transaction_depth -= 1
        self.conn.info.transaction_status = 2 if self.conn.transaction_depth else 0
        return False


def _request(**kwargs):
    values = {"limit": 1, "sites": ("PokerStars",), "metrics": ("3bet",)}
    values.update(kwargs)
    return live_extract.LiveExtractRequest(**values)


@pytest.fixture(autouse=True)
def _stub_definition_resource_for_projection_unit_tests(request, monkeypatch):
    if request.node.name.startswith("test_native_"):
        monkeypatch.setattr(live_extract, "_installed_pt4_definitions", lambda: ("a" * 64, "4.19.1"))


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
    monkeypatch.setattr(live_extract, "_resolve_cash_projection_metrics", lambda _metrics: {})
    out = tmp_path / "private-run"

    result = live_extract.extract_live_bundle(Pt4Config(), _request(), out)

    assert result.source_mode == "live_pt4"
    assert result.selected_hand_count == result.pt4_player_row_count == 1
    assert result.transaction_read_only == result.default_transaction_read_only == "on"
    assert result.pt4_version == "4.19.1"
    assert result.definition_fingerprint == "a" * 64
    assert result.native_player_projection is None
    assert conn.closed
    if os.name != "nt":  # on Windows the run directory's ACL protects it, not mode bits
        assert stat.S_IMODE(out.stat().st_mode) == 0o700
    assert [query for query, _params in conn.statements[:2]] == [
        "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY",
        "SET LOCAL statement_timeout = '30s'",
    ]
    assert any(query.startswith("SHOW transaction_read_only") for query, _params in conn.statements)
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
    assert manifest["native_metric_status"] == {
        "pfr": "UNAVAILABLE_UNSUPPORTED_OR_AMBIGUOUS_INSTALLED_DEFINITION",
        "3bet": "UNAVAILABLE_UNSUPPORTED_OR_AMBIGUOUS_INSTALLED_DEFINITION",
    }
    assert "cnt_pfr_opp" not in manifest["optional_missing_fields"]
    assert not any("cnt_pfr_opp" in query for query, _params in conn.statements)


def test_vpip_limitation_status_is_preserved_when_native_join_is_unavailable(tmp_path, monkeypatch) -> None:
    conn = FakeConn()
    conn.reference_rows = [(10, 4, "BTN", "Player1", True)]
    monkeypatch.setattr(live_extract, "connect_pt4", lambda _config: conn)
    monkeypatch.setattr(live_extract, "_installed_pt4_definitions", lambda: (None, None))

    result = live_extract.extract_live_bundle(Pt4Config(), _request(metrics=("vpip",)), tmp_path / "private")

    assert result.native_metric_status["vpip"] == "event_numerator_only_denominator_unavailable_unverified_action_join"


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


def test_non_native_extract_does_not_require_native_join_columns(tmp_path, monkeypatch) -> None:
    conn = FakeConn()
    conn.columns["cash_hand_summary"].difference_update({"cnt_players_f", "id_limit"})
    conn.columns["cash_hand_player_statistics"].difference_update({"id_limit", "id_action_p"})
    monkeypatch.setattr(live_extract, "connect_pt4", lambda _config: conn)
    monkeypatch.setattr(live_extract, "_installed_pt4_definitions", lambda: (None, None))

    result = live_extract.extract_live_bundle(Pt4Config(), _request(metrics=("3bet",)), tmp_path / "private")

    assert result.selected_hand_count == 1
    assert not result.native_projection_counts


@pytest.mark.parametrize(
    ("metric", "columns", "status"),
    [
        ("vpip", ("flg_vpip",), "READY_WITH_DOCUMENTED_LIMITATIONS"),
        ("3bet", ("flg_p_3bet", "flg_p_3bet_opp"), "READY_WITH_DOCUMENTED_LIMITATIONS"),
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
    monkeypatch.setattr(live_extract, "_resolve_cash_projection_metrics", lambda _metrics: {})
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
    assert set(provenance["native_metric_status"]) == {metric}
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
    resolved = (_vpip_resolved("Cash Player"),)

    with pytest.raises(RuntimeError, match="typed exact-cohort evidence"):
        live_extract.fetch_native_projection_rows(resolved, (10,), FakeConn())


def _vpip_resolved(category: str):
    prefix = "cash_hand_player_statistics" if category == "Cash Player" else "tourney_hand_player_statistics"
    components = [
        SimpleNamespace(
            name="cnt_vpip",
            evaluator_key="boolean_sum",
            physical_inputs=(f"{prefix}.flg_vpip",),
        ),
        SimpleNamespace(
            name="cnt_hands",
            evaluator_key="positive_hand_id_count",
            physical_inputs=(f"{prefix}.id_hand",),
        ),
    ]
    if category == "Cash Player":
        components.extend(
            (
                SimpleNamespace(
                    name="cnt_walks",
                    evaluator_key="cash_walk_count",
                    physical_inputs=("cash_hand_summary.cnt_players_f", "lookup_actions_p.action"),
                ),
                SimpleNamespace(
                    name="cnt_p_no_action",
                    evaluator_key="cash_no_action_count",
                    physical_inputs=("cash_hand_summary.cnt_players_f", "lookup_actions_p.action"),
                ),
            )
        )
    else:
        components.append(
            SimpleNamespace(
                name="cnt_walks",
                evaluator_key="tournament_walk_count",
                physical_inputs=("lookup_actions_p.action",),
            )
        )
    leaves = tuple(sorted({leaf for item in components for leaf in item.physical_inputs}))
    return SimpleNamespace(
        status=SimpleNamespace(value="supported"),
        metric=SimpleNamespace(name="vpip", category=category),
        components=tuple(components),
        physical_inputs=leaves,
    )


def _full_context_evidence(
    resolved, hand_ids: tuple[int, ...], conn: FakeConn, player_hand_ids: tuple[tuple[int, int], ...]
):
    plan = live_extract._native_projection_plan(resolved)
    kind = live_extract._native_projection_metric_kind(resolved)
    context = live_extract._native_projection_context(kind, resolved, plan)
    schema_fingerprint = live_extract._projection_schema_fingerprint(conn, plan, context)
    definition_fingerprint = live_extract._definition_resource_fingerprint()
    contract_fingerprint = live_extract._projection_context_fingerprint(context)
    selected_hand_ids = tuple(sorted(hand_ids))
    selected_player_hand_ids = tuple(sorted(player_hand_ids))
    hand_ids_fingerprint = live_extract._hand_ids_fingerprint(selected_hand_ids)
    player_hand_fingerprint = live_extract._player_hand_fingerprint(selected_player_hand_ids)
    cohort_fingerprint = live_extract._cohort_fingerprint(selected_hand_ids, selected_player_hand_ids)
    probe_plan_fingerprint = live_extract._projection_probe_plan_fingerprint(
        context, plan, hand_ids_fingerprint, cohort_fingerprint
    )
    snapshot_fingerprint = live_extract._snapshot_fingerprint(conn)
    join_evidence = tuple(
        live_extract.ExactCohortJoinEvidence(
            contract_id=contract_id,
            status="VERIFIED_EMPIRICAL",
            scope="EXACT_SELECTED_COHORT",
            schema_fingerprint=schema_fingerprint,
            definition_fingerprint=definition_fingerprint,
            contract_fingerprint=contract_fingerprint,
            probe_plan_fingerprint=probe_plan_fingerprint,
            cohort_fingerprint=cohort_fingerprint,
            snapshot_fingerprint=snapshot_fingerprint,
            transaction_read_only=True,
            default_transaction_read_only=True,
            same_transaction=True,
            row_multiplication_count=0,
            unmatched_nonnull_source_rows=0,
            duplicate_destination_key_count=0,
            missing_required_source_identities=0,
            connection_ref=conn,
            _seal=live_extract._EXACT_JOIN_EVIDENCE_SEAL,
        )
        for contract_id in sorted(context.required_joins)
    )
    return live_extract.NativeProjectionEvidence(
        schema_fingerprint=schema_fingerprint,
        definition_fingerprint=definition_fingerprint,
        contract_fingerprint=contract_fingerprint,
        probe_plan_fingerprint=probe_plan_fingerprint,
        cohort_fingerprint=cohort_fingerprint,
        snapshot_fingerprint=snapshot_fingerprint,
        hand_ids_fingerprint=hand_ids_fingerprint,
        player_hand_fingerprint=player_hand_fingerprint,
        selected_hand_ids=selected_hand_ids,
        selected_player_hand_ids=selected_player_hand_ids,
        join_evidence=join_evidence,
        transaction_read_only=True,
        default_transaction_read_only=True,
        same_transaction=True,
        exact_selected_cohort=True,
        connection_ref=conn,
        _seal=live_extract._NATIVE_PROJECTION_EVIDENCE_SEAL,
    )


def test_exact_cash_producer_projects_the_selected_player_hand_set_inside_one_snapshot(monkeypatch) -> None:
    conn = FakeConn(selected_ids=(10,))
    conn.reference_rows = [(10, 4, "BTN", "Player1", True)]
    conn.projection_rows = [(10, 4, 10, False, 1, True, 10, 2, "")]
    resolved = _vpip_resolved("Cash Player")
    monkeypatch.setattr(live_extract, "_installed_pt4_definitions", lambda: ("a" * 64, "4.19.1"))
    monkeypatch.setattr(live_extract, "_resolve_cash_projection_metrics", lambda _metrics: {"vpip": resolved})
    original_fetch = live_extract.fetch_native_projection_rows
    observed_evidence = []

    def capture_fetch(metrics, hand_ids, connection, evidence):
        observed_evidence.append((connection, tuple(hand_ids), evidence, connection.info.transaction_status))
        return original_fetch(metrics, hand_ids, connection, evidence)

    monkeypatch.setattr(live_extract, "fetch_native_projection_rows", capture_fetch)
    _, _, _, _, status, counts = live_extract._fetch_population(
        conn,
        _request(metrics=("vpip",)),
        ("id_hand", "id_player", "position", "flg_vpip"),
    )

    assert status == {"vpip": "EXACT_COHORT_PROJECTED_CASH_ONLY"}
    assert counts["vpip"]["player_hand_rows"] == 1
    assert len(observed_evidence) == 1
    evidence_conn, evidence_hands, evidence, transaction_status = observed_evidence[0]
    assert evidence_conn is conn
    assert evidence_hands == (10,)
    assert evidence.selected_hand_ids == (10,)
    assert evidence.selected_player_hand_ids == ((10, 4),)
    assert evidence.connection_ref is conn
    assert transaction_status == 2
    assert {item.scope for item in evidence.join_evidence} == {"EXACT_SELECTED_COHORT"}
    exact_queries = [query for query, _params in conn.statements if "duplicate_groups" in query]
    assert len(exact_queries) == 2
    assert all("source.id_hand = ANY(%s)" in query and "LIMIT" not in query for query in exact_queries)
    assert all(params == ([10], [10]) for query, params in conn.statements if "duplicate_groups" in query)
    assert conn.info.transaction_status == 0


def test_exact_cash_producer_fails_closed_when_join_source_grain_misses_selected_pairs(monkeypatch) -> None:
    conn = FakeConn(selected_ids=(10,))
    conn.reference_rows = [(10, 4, "BTN", "Player1", True), (10, 5, "CO", "Player2", False)]
    conn.raw_pairs = [(10, 4)]
    conn.projection_rows = [(10, 4, 10, False, 1, True, 10, 2, "")]
    resolved = _vpip_resolved("Cash Player")
    monkeypatch.setattr(live_extract, "_installed_pt4_definitions", lambda: ("a" * 64, "4.19.1"))
    monkeypatch.setattr(live_extract, "_resolve_cash_projection_metrics", lambda _metrics: {"vpip": resolved})

    with pytest.raises(RuntimeError, match="do not exactly match the source statistics cohort"):
        live_extract._fetch_population(
            conn,
            _request(metrics=("vpip",)),
            ("id_hand", "id_player", "position", "flg_vpip"),
        )

    assert not any(query.startswith("SELECT stats.id_hand, stats.id_player,") for query, _params in conn.statements)
    assert conn.info.transaction_status == 0


@pytest.mark.parametrize("players_f,expected_component", [(1, "cnt_walks"), (5, "cnt_p_no_action")])
def test_native_cash_vpip_projection_requires_verified_joins_and_preserves_exclusion_categories(
    players_f, expected_component
) -> None:
    resolved = (_vpip_resolved("Cash Player"),)
    action = ""
    values_by_leaf = {
        "cash_hand_player_statistics.flg_vpip": False,
        "cash_hand_player_statistics.id_hand": 101,
        "cash_hand_summary.cnt_players_f": players_f,
        "lookup_actions_p.action": action,
    }
    plan_leaves = tuple(sorted(values_by_leaf))
    projected = (101, 9, 101, False, 4, *(values_by_leaf[name] for name in plan_leaves))
    conn = FakeConn(projection_rows=(projected,))

    plan, rows = live_extract.fetch_native_projection_rows(
        resolved, (101,), conn, _full_context_evidence(resolved, (101,), conn, ((101, 9),))
    )
    components = live_extract.evaluate_native_projection_row(resolved, plan, rows[0])

    assert rows[0].hand_id == 101
    assert rows[0].player_id == 9
    assert components["cnt_vpip"] == 0
    assert components["cnt_hands"] == 1
    assert components[expected_component] == 1
    other = "cnt_p_no_action" if expected_component == "cnt_walks" else "cnt_walks"
    assert components[other] == 0
    counters = live_extract.aggregate_native_vpip_components(resolved, plan, rows)
    assert counters.vpip_events == 0
    assert counters.hand_participations == 1
    assert counters.walk_exclusions + counters.no_action_exclusions == 1
    assert counters.walk_no_action_overlap_rows == 0
    assert counters.opportunities == 0


def test_native_cash_vpip_event_is_projected_independently_of_exclusions() -> None:
    resolved = (_vpip_resolved("Cash Player"),)
    values_by_leaf = {
        "cash_hand_player_statistics.flg_vpip": True,
        "cash_hand_player_statistics.id_hand": 102,
        "cash_hand_summary.cnt_players_f": 5,
        "lookup_actions_p.action": "r",
    }
    leaves = tuple(sorted(values_by_leaf))
    projected = (102, 9, 102, False, 4, *(values_by_leaf[name] for name in leaves))
    conn = FakeConn(projection_rows=(projected,))
    plan, rows = live_extract.fetch_native_projection_rows(
        resolved, (102,), conn, _full_context_evidence(resolved, (102,), conn, ((102, 9),))
    )

    counters = live_extract.aggregate_native_vpip_components(resolved, plan, rows)

    assert counters.vpip_events == 1
    assert counters.hand_participations == 1
    assert counters.walk_exclusions == 0
    assert counters.no_action_exclusions == 0
    assert counters.opportunities == 1
    query, params = conn.statements[-1]
    assert "LEFT JOIN public.cash_hand_summary" in query
    assert "LEFT JOIN public.lookup_actions" in query
    assert params == ([102],)


def test_native_tournament_vpip_uses_tournament_walk_definition() -> None:
    resolved = (_vpip_resolved("Tournament Player"),)
    values_by_leaf = {
        "tourney_hand_player_statistics.flg_vpip": False,
        "tourney_hand_player_statistics.id_hand": 201,
        "lookup_actions_p.action": "",
    }
    leaves = tuple(sorted(values_by_leaf))
    projected = (201, 12, 201, False, 3, *(values_by_leaf[name] for name in leaves))
    conn = FakeConn(projection_rows=(projected,))

    plan, rows = live_extract.fetch_native_projection_rows(
        resolved, (201,), conn, _full_context_evidence(resolved, (201,), conn, ((201, 12),))
    )
    components = live_extract.evaluate_native_projection_row(resolved, plan, rows[0])

    assert components == {"cnt_vpip": 0, "cnt_hands": 1, "cnt_walks": 1}
    counters = live_extract.aggregate_native_vpip_components(resolved, plan, rows)
    assert counters.vpip_events == 0
    assert counters.hand_participations == 1
    assert counters.walk_exclusions == 1
    assert counters.no_action_exclusions == 0
    assert counters.opportunities == 0
    query = conn.statements[-1][0]
    assert "LEFT JOIN public.tourney_hand_summary" in query
    assert "tourney_hand_summary AS hand_summary ON stats.id_hand = hand_summary.id_hand" in query


def test_native_projection_rejects_join_evidence_with_unverified_status_before_query() -> None:
    resolved = (_vpip_resolved("Cash Player"),)
    conn = FakeConn(projection_rows=((101, 9, 101, False, 4, True, 101, 5, "r"),))
    evidence = _full_context_evidence(resolved, (101,), conn, ((101, 9),))
    first = replace(evidence.join_evidence[0], status="AMBIGUOUS")
    joins = replace(evidence, join_evidence=(first, *evidence.join_evidence[1:]))

    with pytest.raises(RuntimeError, match="exact-cohort empirical"):
        live_extract.fetch_native_projection_rows(resolved, (101,), conn, joins)
    assert not any("SELECT stats.id_hand" in statement for statement, _ in conn.statements)


def test_native_projection_refuses_non_read_only_session_before_projection_query() -> None:
    resolved = (_vpip_resolved("Cash Player"),)
    conn = FakeConn(projection_rows=((101, 9, 101, False, 4, True, 101, 5, "r"),))
    evidence = _full_context_evidence(resolved, (101,), conn, ((101, 9),))
    conn.tx_gate = "off"

    with pytest.raises(RuntimeError, match="transaction_read_only=on"):
        live_extract.fetch_native_projection_rows(resolved, (101,), conn, evidence)
    assert not any("SELECT stats.id_hand" in statement for statement, _ in conn.statements)


@pytest.mark.parametrize(
    ("field_name", "replacement", "message"),
    [
        ("schema_fingerprint", "b" * 64, "schema fingerprint"),
        ("definition_fingerprint", "b" * 64, "definition fingerprint"),
        ("contract_fingerprint", "b" * 64, "contract fingerprint does not match"),
        ("probe_plan_fingerprint", "b" * 64, "probe plan fingerprint"),
        ("cohort_fingerprint", "b" * 64, "cohort fingerprint"),
        ("snapshot_fingerprint", "b" * 64, "snapshot does not match"),
        ("same_transaction", False, "active transaction"),
        ("exact_selected_cohort", False, "exact selected cohort"),
        ("transaction_read_only", False, "read-only transaction"),
        ("default_transaction_read_only", False, "read-only transaction"),
    ],
)
def test_native_projection_rejects_mismatched_typed_provenance_before_projection_sql(
    field_name, replacement, message
) -> None:
    resolved = (_vpip_resolved("Cash Player"),)
    conn = FakeConn(projection_rows=((101, 9, 101, False, 4, True, 101, 5, "r"),))
    evidence = _full_context_evidence(resolved, (101,), conn, ((101, 9),))
    nested_changes = {field_name: replacement} if hasattr(evidence.join_evidence[0], field_name) else {}
    join_evidence = tuple(replace(item, **nested_changes) for item in evidence.join_evidence)
    evidence = replace(evidence, **{field_name: replacement}, join_evidence=join_evidence)

    with pytest.raises(RuntimeError, match=message):
        live_extract.fetch_native_projection_rows(resolved, (101,), conn, evidence)
    assert not any("SELECT stats.id_hand" in statement for statement, _ in conn.statements)


def test_native_projection_rejects_different_identity_set_and_other_connection() -> None:
    resolved = (_vpip_resolved("Cash Player"),)
    conn = FakeConn(projection_rows=((101, 9, 101, False, 4, True, 101, 5, "r"),))
    evidence = _full_context_evidence(resolved, (101,), conn, ((101, 9),))
    wrong_identity_evidence = replace(evidence, selected_player_hand_ids=((101, 10),))

    with pytest.raises(RuntimeError, match="fingerprint is inconsistent"):
        live_extract.fetch_native_projection_rows(resolved, (101,), conn, wrong_identity_evidence)
    with pytest.raises(RuntimeError, match="different hand selection"):
        live_extract.fetch_native_projection_rows(resolved, (102,), conn, evidence)
    with pytest.raises(RuntimeError, match="does not belong to this active transaction"):
        live_extract.fetch_native_projection_rows(resolved, (101,), FakeConn(), evidence)


def test_native_projection_rejects_projected_identity_set_drift() -> None:
    resolved = (_vpip_resolved("Cash Player"),)
    projected = (101, 10, 101, False, 4, True, 101, 5, "r")
    conn = FakeConn(projection_rows=(projected,))
    evidence = _full_context_evidence(resolved, (101,), conn, ((101, 9),))

    with pytest.raises(RuntimeError, match="do not match the evidence-bound player-hand cohort"):
        live_extract.fetch_native_projection_rows(resolved, (101,), conn, evidence)


def test_native_projection_rejects_ended_or_non_repeatable_transaction() -> None:
    resolved = (_vpip_resolved("Cash Player"),)
    conn = FakeConn(projection_rows=((101, 9, 101, False, 4, True, 101, 5, "r"),))
    evidence = _full_context_evidence(resolved, (101,), conn, ((101, 9),))
    conn.info.transaction_status = 0

    with pytest.raises(RuntimeError, match="active PostgreSQL transaction"):
        live_extract.fetch_native_projection_rows(resolved, (101,), conn, evidence)

    conn.info.transaction_status = 2
    conn.isolation = "read committed"
    with pytest.raises(RuntimeError, match="REPEATABLE READ"):
        live_extract.fetch_native_projection_rows(resolved, (101,), conn, evidence)


def test_native_projection_old_prefix_join_results_are_rejected() -> None:
    resolved = (_vpip_resolved("Cash Player"),)
    conn = FakeConn()
    prefix_results = tuple(
        SimpleNamespace(relation=name, status="VERIFIED_EMPIRICAL")
        for name in sorted(
            live_extract._native_vpip_context(resolved, live_extract._native_projection_plan(resolved)).required_joins
        )
    )

    with pytest.raises(RuntimeError, match="prefix JoinResult is rejected"):
        live_extract.fetch_native_projection_rows(resolved, (101,), conn, prefix_results)
    assert not conn.statements


def test_native_projection_rejects_empty_source_result_instead_of_zero_counts() -> None:
    resolved = (_vpip_resolved("Cash Player"),)
    conn = FakeConn(projection_rows=())

    with pytest.raises(RuntimeError, match="returned no source rows"):
        live_extract.fetch_native_projection_rows(
            resolved, (101,), conn, _full_context_evidence(resolved, (101,), conn, ((101, 9),))
        )


def test_native_vpip_aggregation_rejects_null_event_instead_of_substituting_zero() -> None:
    resolved = (_vpip_resolved("Cash Player"),)
    values = (None, 101, 5, "r")
    row = live_extract.NativeProjectionRow(101, 9, values)
    plan = live_extract._native_projection_plan(resolved)

    with pytest.raises(TypeError, match="boolean or numeric 0/1"):
        live_extract.aggregate_native_vpip_components(resolved, plan, [row])


@pytest.mark.parametrize("hand_ids", [(0,), (-1,), (True,), (1, 1), tuple(range(100_001))])
def test_native_projection_rejects_invalid_or_unbounded_hand_selection(hand_ids) -> None:
    resolved = (_vpip_resolved("Cash Player"),)

    with pytest.raises(ValueError, match="invalid or exceeds|contains duplicates"):
        live_extract.fetch_native_projection_rows(resolved, hand_ids, FakeConn())


@pytest.mark.parametrize(
    "projected",
    [
        (
            (101, 9, 101, False, 4, True, 101, 5, "r"),
            (101, 9, 101, False, 4, True, 101, 5, "r"),
        ),
        ((101, 9, None, False, 4, True, 101, 5, "r"),),
        ((101, 9, 101, True, None, True, 101, 5, "r"),),
    ],
)
def test_native_projection_rejects_join_multiplication_or_unmatched_keys(projected) -> None:
    resolved = (_vpip_resolved("Cash Player"),)
    conn = FakeConn(projection_rows=projected)

    with pytest.raises(RuntimeError):
        live_extract.fetch_native_projection_rows(
            resolved, (101,), conn, _full_context_evidence(resolved, (101,), conn, ((101, 9),))
        )


def _threebet_resolved():
    components = tuple(
        SimpleNamespace(name=name, evaluator_key="boolean_sum", physical_inputs=(leaf,))
        for name, leaf in (
            ("cnt_p_3bet", "cash_hand_player_statistics.flg_p_3bet"),
            ("cnt_p_3bet_opp", "cash_hand_player_statistics.flg_p_3bet_opp"),
        )
    )
    return SimpleNamespace(
        status=SimpleNamespace(value="supported"),
        metric=SimpleNamespace(name="3bet", category="Cash Player"),
        components=components,
        physical_inputs=tuple(leaf for component in components for leaf in component.physical_inputs),
    )


@pytest.mark.parametrize("event", [True, None])
def test_native_cash_threebet_player_projection_uses_exact_source_flags(monkeypatch, tmp_path, event) -> None:
    conn = FakeConn(selected_ids=(10,))
    conn.reference_rows = [(10, 4, "BTN", "Player1", True, True)]
    conn.projection_by_metric["3bet"] = [(10, 4, event, True)]
    resolved = _threebet_resolved()
    monkeypatch.setattr(live_extract, "connect_pt4", lambda _config: conn)
    monkeypatch.setattr(live_extract, "_installed_pt4_definitions", lambda: ("a" * 64, "4.19.1"))
    monkeypatch.setattr(live_extract, "_resolve_cash_projection_metrics", lambda _metrics: {"3bet": resolved})

    bundle = live_extract.extract_live_bundle(
        Pt4Config(), _request(metrics=("3bet",)), tmp_path / "private", include_native_player_projections=True
    )
    result = bundle.native_player_projection
    assert result is not None
    assert result.projection_complete is (event is not None)
    assert not any("duplicate_groups" in query for query, _params in conn.statements)
    assert any("stats.flg_p_3bet, stats.flg_p_3bet_opp" in query for query, _params in conn.statements)
    if event is None:
        assert result.player_hand_counters == {}
        assert result.native_metric_status["3bet"] == "UNAVAILABLE_EXACT_COHORT_PROJECTION_FAILED"
    else:
        counters = result.player_hand_counters["3bet"][(10, 4)]
        assert (counters.events, counters.opportunities) == (1, 1)
        assert bundle.native_projection_counts["3bet"]["threebet_events"] == 1


def _pfr_resolved(category: str):
    prefix = "cash_hand_player_statistics" if category == "Cash Player" else "tourney_hand_player_statistics"
    limit = "cash_limit.amt_bb" if category == "Cash Player" else "tourney_blinds.amt_bb"
    components = (
        SimpleNamespace(
            name="cnt_pfr",
            evaluator_key="positive_raise_count",
            physical_inputs=(f"{prefix}.cnt_p_raise",),
        ),
        SimpleNamespace(
            name="cnt_pfr_opp",
            evaluator_key="pfr_opportunity",
            physical_inputs=(
                f"{prefix}.amt_ante",
                f"{prefix}.amt_before",
                f"{prefix}.amt_blind",
                f"{prefix}.amt_p_raise_facing",
                limit,
                f"{prefix}.cnt_p_face_limpers",
                f"{prefix}.flg_p_3bet_opp",
                f"{prefix}.flg_p_4bet_opp",
                f"{prefix}.flg_p_open_opp",
                "lookup_actions_p.action",
            ),
        ),
    )
    leaves = tuple(sorted({name for component in components for name in component.physical_inputs}))
    return (
        SimpleNamespace(
            status=SimpleNamespace(value="supported"),
            metric=SimpleNamespace(name="pfr", category=category),
            components=components,
            physical_inputs=leaves,
        ),
    )


@pytest.mark.parametrize("mismatched_pfr", [False, True])
@pytest.mark.parametrize("with_bundle", [False, True])
def test_native_cash_player_projection_is_private_exact_and_all_or_nothing(
    monkeypatch, tmp_path, mismatched_pfr, with_bundle
) -> None:
    conn = FakeConn(selected_ids=(10,))
    conn.reference_rows = [(10, 4, "BTN", "Player1", True)]
    vpip = _vpip_resolved("Cash Player")
    pfr = _pfr_resolved("Cash Player")[0]
    pfr_plan = live_extract._native_projection_plan((pfr,))
    pfr_values = _pfr_leaves("Cash Player")
    conn.projection_by_metric = {
        "vpip": [(10, 4, 10, False, 1, True, 10, 2, "c")],
        "pfr": [
            (11 if mismatched_pfr else 10, 4, False, 7, 9, 1, 1, *(pfr_values[n] for n in pfr_plan.physical_inputs))
        ],
    }
    monkeypatch.setattr(live_extract, "connect_pt4", lambda _config: conn)
    monkeypatch.setattr(live_extract, "_installed_pt4_definitions", lambda: ("a" * 64, "4.19.1"))
    monkeypatch.setattr(live_extract, "_resolve_cash_projection_metrics", lambda _metrics: {"vpip": vpip, "pfr": pfr})

    request = _request(metrics=("vpip", "pfr"))
    if with_bundle:
        bundle = live_extract.extract_live_bundle(
            Pt4Config(), request, tmp_path / "private", include_native_player_projections=True
        )
        result = bundle.native_player_projection
        assert result is not None
        manifest = Path(bundle.manifest_path).read_text(encoding="utf-8")
        assert "player_hand_counters" not in manifest
        assert "(10, 4)" not in manifest
        assert any("x.history" in query for query, _params in conn.statements)
    else:
        result = live_extract.extract_native_cash_player_projections(Pt4Config(), request)

    assert result.selected_hand_count == result.selected_player_hand_count == 1
    assert result.projection_complete is not mismatched_pfr
    assert result.transaction_read_only == result.default_transaction_read_only == "on"
    assert conn.closed
    assert "(10, 4)" not in repr(result)
    assert sum(query.startswith("SET TRANSACTION ISOLATION LEVEL") for query, _params in conn.statements) == 1
    assert sum(query.startswith("SELECT h.id_hand, md5") for query, _params in conn.statements) == 1
    if not with_bundle:
        assert not any("x.history" in query for query, _params in conn.statements)
    if mismatched_pfr:
        assert result.player_hand_counters == {}
        assert result.native_metric_status["pfr"] == "UNAVAILABLE_EXACT_COHORT_PROJECTION_FAILED"
    else:
        assert set(result.player_hand_counters) == {"vpip", "pfr"}
        assert all(set(rows) == {(10, 4)} for rows in result.player_hand_counters.values())
        assert result.player_hand_counters["vpip"][(10, 4)].events == 1
        assert result.player_hand_counters["vpip"][(10, 4)].opportunities == 1
        assert result.player_hand_counters["pfr"][(10, 4)].events == 0
        assert result.player_hand_counters["pfr"][(10, 4)].opportunities == 1


def test_exact_cash_pfr_producer_uses_action_and_limit_evidence(monkeypatch) -> None:
    conn = FakeConn(selected_ids=(10,))
    conn.reference_rows = [(10, 4, "BTN", "Player1")]
    resolved = _pfr_resolved("Cash Player")[0]
    plan = live_extract._native_projection_plan((resolved,))
    leaf_values = {
        "cash_hand_player_statistics.amt_ante": Decimal("0.10"),
        "cash_hand_player_statistics.amt_before": Decimal("0.80"),
        "cash_hand_player_statistics.amt_blind": Decimal("0.10"),
        "cash_hand_player_statistics.amt_p_raise_facing": Decimal("0.20"),
        "cash_hand_player_statistics.cnt_p_face_limpers": 0,
        "cash_hand_player_statistics.cnt_p_raise": 0,
        "cash_hand_player_statistics.flg_p_3bet_opp": False,
        "cash_hand_player_statistics.flg_p_4bet_opp": False,
        "cash_hand_player_statistics.flg_p_open_opp": True,
        "cash_limit.amt_bb": Decimal("0.20"),
        "lookup_actions_p.action": "cc",
    }
    conn.projection_rows = [(10, 4, False, 7, 9, 1, 1, *(leaf_values[name] for name in plan.physical_inputs))]
    monkeypatch.setattr(live_extract, "_installed_pt4_definitions", lambda: ("a" * 64, "4.19.1"))
    monkeypatch.setattr(live_extract, "_resolve_cash_projection_metrics", lambda _metrics: {"pfr": resolved})
    _, _, _, _, status, counts = live_extract._fetch_population(
        conn, _request(metrics=("pfr",)), ("id_hand", "id_player", "position")
    )
    assert status == {"pfr": "EXACT_COHORT_PROJECTED_CASH_ONLY"}
    assert counts["pfr"]["player_hand_rows"] == 1
    assert counts["pfr"]["pfr_opportunities"] == 1
    join_sql = [query for query, _params in conn.statements if "duplicate_groups" in query]
    assert len(join_sql) == 2
    assert any("cash_limit" in query for query in join_sql)
    assert all("WHERE source.id_hand = ANY(%s)" in query for query in join_sql)


def test_exact_native_pfr_projection_stays_unsupported_for_player_comparator(tmp_path, monkeypatch) -> None:
    conn = FakeConn()
    conn.reference_rows = [(10, 4, "BTN", "Player1")]
    resolved = _pfr_resolved("Cash Player")[0]
    plan = live_extract._native_projection_plan((resolved,))
    values_by_leaf = _pfr_leaves("Cash Player")
    conn.projection_rows = [(10, 4, False, 7, 9, 1, 1, *(values_by_leaf[name] for name in plan.physical_inputs))]
    monkeypatch.setattr(live_extract, "connect_pt4", lambda _config: conn)
    monkeypatch.setattr(live_extract, "_installed_pt4_definitions", lambda: ("a" * 64, "4.19.1"))
    monkeypatch.setattr(live_extract, "_resolve_cash_projection_metrics", lambda _metrics: {"pfr": resolved})

    result = live_extract.extract_live_bundle(Pt4Config(), _request(metrics=("pfr",)), tmp_path / "private")

    assert result.native_metric_status["pfr"] == "EXACT_COHORT_PROJECTED_CASH_ONLY"
    assert result.unsupported_metrics == ()


def test_native_projection_failure_is_unavailable_not_an_extraction_abort(monkeypatch) -> None:
    conn = FakeConn()
    resolved = _pfr_resolved("Cash Player")[0]
    monkeypatch.setattr(live_extract, "_resolve_cash_projection_metrics", lambda _metrics: {"pfr": resolved})
    monkeypatch.setattr(
        live_extract,
        "_exact_cash_join_evidence",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("synthetic join failure")),
    )

    _, histories, reference_rows, _, status, counts = live_extract._fetch_population(
        conn, _request(metrics=("pfr",)), ("id_hand", "id_player", "position")
    )

    assert histories and reference_rows
    assert status == {"pfr": "UNAVAILABLE_EXACT_COHORT_PROJECTION_FAILED"}
    assert not counts


def test_missing_threebet_leaf_preserves_history_extraction(monkeypatch, tmp_path) -> None:
    conn = FakeConn()
    conn.columns["cash_hand_player_statistics"].remove("flg_p_3bet_opp")
    conn.reference_rows = [(10, 4, "BTN", "Player1")]
    monkeypatch.setattr(live_extract, "connect_pt4", lambda _config: conn)
    monkeypatch.setattr(
        live_extract, "_resolve_cash_projection_metrics", lambda _metrics: {"3bet": _threebet_resolved()}
    )
    result = live_extract.extract_live_bundle(Pt4Config(), _request(metrics=("3bet",)), tmp_path / "private")
    assert result.selected_hand_count == 1
    assert result.unsupported_metrics == ("3bet",)
    assert result.native_metric_status["3bet"] == "UNAVAILABLE_UNSUPPORTED_OR_AMBIGUOUS_INSTALLED_DEFINITION"
    assert not any("stats.flg_p_3bet," in query for query, _params in conn.statements)


def _pfr_leaves(category: str, *, action: str = "cc", raises: int = 0):
    prefix = "cash_hand_player_statistics" if category == "Cash Player" else "tourney_hand_player_statistics"
    limit = "cash_limit.amt_bb" if category == "Cash Player" else "tourney_blinds.amt_bb"
    return {
        f"{prefix}.amt_ante": Decimal("0.10"),
        f"{prefix}.amt_before": Decimal("0.80"),
        f"{prefix}.amt_blind": Decimal("0.10"),
        f"{prefix}.amt_p_raise_facing": Decimal("0.20"),
        f"{prefix}.cnt_p_raise": raises,
        f"{prefix}.cnt_p_face_limpers": 0,
        f"{prefix}.flg_p_3bet_opp": False,
        f"{prefix}.flg_p_4bet_opp": False,
        f"{prefix}.flg_p_open_opp": True,
        limit: Decimal("0.70"),
        "lookup_actions_p.action": action,
    }


def test_native_cash_pfr_projection_requires_verified_action_and_cash_limit_joins() -> None:
    resolved = _pfr_resolved("Cash Player")
    values_by_leaf = _pfr_leaves("Cash Player", action="cc", raises=3)
    plan_leaves = tuple(sorted(values_by_leaf))
    projected = (101, 9, False, 4, 2, 4, 4, *(values_by_leaf[name] for name in plan_leaves))
    conn = FakeConn(projection_rows=(projected,))

    plan, rows = live_extract.fetch_native_projection_rows(
        resolved, (101,), conn, _full_context_evidence(resolved, (101,), conn, ((101, 9),))
    )
    counters = live_extract.aggregate_native_pfr_components(resolved, plan, rows)

    assert counters == live_extract.NativePfrCounts(1, 1, 1, 0)
    query, params = conn.statements[-1]
    assert "LEFT JOIN public.lookup_actions AS action_p" in query
    assert "LEFT JOIN public.cash_limit AS limit_row" in query
    assert "stats.id_limit = limit_row.id_limit" in query
    assert "stats.id_gametype AS __source_gametype" in query
    assert params == ([101],)


def test_native_pfr_projection_fails_before_sql_without_all_empirical_joins() -> None:
    resolved = _pfr_resolved("Cash Player")
    joins = (SimpleNamespace(relation="cash_stats_to_action_p", status="VERIFIED_EMPIRICAL"),)
    conn = FakeConn(projection_rows=())

    with pytest.raises(RuntimeError, match="typed exact-cohort evidence"):
        live_extract.fetch_native_projection_rows(resolved, (101,), conn, joins)
    assert not conn.statements


def test_native_tournament_pfr_uses_hand_specific_blind_relationship() -> None:
    resolved = _pfr_resolved("Tournament Player")
    values_by_leaf = _pfr_leaves("Tournament Player", action="c", raises=0)
    plan_leaves = tuple(sorted(values_by_leaf))
    projected = (201, 12, False, 4, 201, 3, 3, 3, 5, 5, *(values_by_leaf[name] for name in plan_leaves))
    conn = FakeConn(projection_rows=(projected,))

    plan, rows = live_extract.fetch_native_projection_rows(
        resolved, (201,), conn, _full_context_evidence(resolved, (201,), conn, ((201, 12),))
    )
    counters = live_extract.aggregate_native_pfr_components(resolved, plan, rows)
    query = conn.statements[-1][0]

    assert counters == live_extract.NativePfrCounts(1, 0, 0, 0)
    assert "LEFT JOIN public.tourney_hand_summary AS hand_summary" in query
    assert "hand_summary.id_blinds = blind_row.id_blinds" in query
    assert "stats.id_blinds AS __source_blinds" in query
    assert "stats.id_blinds = blind_row.id_blinds" not in query


@pytest.mark.parametrize(
    "markers",
    [
        (False, 4, 201, 3, 4, 3, 5, 5),  # source blind differs from the matched hand summary
        (False, 4, 201, 3, 3, 3, 5, 6),  # tournament gametype differs from hand-specific blind row
    ],
)
def test_native_tournament_pfr_rejects_inconsistent_hand_blind_context(markers) -> None:
    resolved = _pfr_resolved("Tournament Player")
    values_by_leaf = _pfr_leaves("Tournament Player")
    conn = FakeConn(projection_rows=((201, 12, *markers, *(values_by_leaf[name] for name in sorted(values_by_leaf))),))

    with pytest.raises(RuntimeError, match="inconsistent tournament"):
        live_extract.fetch_native_projection_rows(
            resolved, (201,), conn, _full_context_evidence(resolved, (201,), conn, ((201, 12),))
        )


def test_native_pfr_projection_keeps_null_action_unavailable_and_not_zero() -> None:
    resolved = _pfr_resolved("Cash Player")
    values_by_leaf = _pfr_leaves("Cash Player", action="cc", raises=0)
    conn = FakeConn(
        projection_rows=((101, 9, True, None, 2, 4, 4, *(values_by_leaf[name] for name in sorted(values_by_leaf))),)
    )

    with pytest.raises(RuntimeError, match="null or unmatched action key"):
        live_extract.fetch_native_projection_rows(
            resolved, (101,), conn, _full_context_evidence(resolved, (101,), conn, ((101, 9),))
        )


def test_native_pfr_count_is_one_player_hand_event_even_with_multiple_raises() -> None:
    resolved = _pfr_resolved("Cash Player")
    values_by_leaf = _pfr_leaves("Cash Player", action="cc", raises=4)
    plan = live_extract._native_projection_plan(resolved)
    values = tuple(values_by_leaf[name] for name in plan.physical_inputs)
    rows = [live_extract.NativeProjectionRow(101, 9, values)]

    counters = live_extract.aggregate_native_pfr_components(resolved, plan, rows)

    assert counters.pfr_events == 1
    assert counters.pfr_opportunities == 1


@pytest.mark.parametrize(("amount_before", "expected"), [(Decimal("0.80"), 0), (Decimal("0.81"), 1)])
def test_native_tournament_pfr_uses_hand_specific_blind_amount_for_open_opportunity(amount_before, expected):
    resolved = _pfr_resolved("Tournament Player")
    values_by_leaf = _pfr_leaves("Tournament Player", action="c", raises=0)
    values_by_leaf["tourney_hand_player_statistics.amt_before"] = amount_before
    plan = live_extract._native_projection_plan(resolved)
    values = tuple(values_by_leaf[name] for name in plan.physical_inputs)

    components = live_extract.evaluate_native_projection_row(
        resolved, plan, live_extract.NativeProjectionRow(201, 12, values)
    )

    assert components["cnt_pfr_opp"] == expected


def test_native_cash_pfr_rejects_unmatched_limit_row() -> None:
    resolved = _pfr_resolved("Cash Player")
    values_by_leaf = _pfr_leaves("Cash Player")
    conn = FakeConn(
        projection_rows=((101, 9, False, 4, None, 4, None, *(values_by_leaf[name] for name in sorted(values_by_leaf))),)
    )

    with pytest.raises(RuntimeError, match="unmatched required cash limit"):
        live_extract.fetch_native_projection_rows(
            resolved, (101,), conn, _full_context_evidence(resolved, (101,), conn, ((101, 9),))
        )


def test_native_pfr_projection_rejects_multiplication_from_composed_joins() -> None:
    resolved = _pfr_resolved("Cash Player")
    values_by_leaf = _pfr_leaves("Cash Player")
    row = (101, 9, False, 4, 2, 4, 4, *(values_by_leaf[name] for name in sorted(values_by_leaf)))
    conn = FakeConn(projection_rows=(row, row))

    with pytest.raises(RuntimeError, match="multiplied a player-hand identity"):
        live_extract.fetch_native_projection_rows(
            resolved, (101,), conn, _full_context_evidence(resolved, (101,), conn, ((101, 9),))
        )


def test_native_pfr_aggregate_keeps_null_numeric_input_unavailable() -> None:
    resolved = _pfr_resolved("Cash Player")
    values_by_leaf = _pfr_leaves("Cash Player", action="c")
    values_by_leaf["cash_hand_player_statistics.amt_ante"] = None
    plan = live_extract._native_projection_plan(resolved)
    row = live_extract.NativeProjectionRow(101, 9, tuple(values_by_leaf[name] for name in plan.physical_inputs))

    with pytest.raises(ValueError, match="numeric leaf is SQL NULL"):
        live_extract.aggregate_native_pfr_components(resolved, plan, [row])
