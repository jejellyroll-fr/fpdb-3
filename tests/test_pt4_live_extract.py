"""Mocked tests for the guarded, bounded live PT4 extraction contract."""

from __future__ import annotations

import csv
import json
import os
import stat
from contextlib import nullcontext
from pathlib import Path

import pytest

from fpdb_3_legacy.pt4_adapter import Pt4Config, live_extract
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


def test_missing_aggregate_pfr_opportunity_marks_pfr_unsupported(tmp_path, monkeypatch) -> None:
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
    assert manifest["optional_missing_fields"] == ["cnt_pfr_opp"]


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
