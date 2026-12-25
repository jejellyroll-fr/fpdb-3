from __future__ import annotations

import io
import json
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.pt4_adapter.live_extract import NativeCashPlayerHandCounters, NativeCashPlayerProjectionResult
from tools import pt4_top20_live as live


def test_cohort_metadata_records_source_and_filters() -> None:
    extraction = SimpleNamespace(
        selected_hand_count=2,
        pt4_player_row_count=4,
        pt4_version="4.1",
        definition_fingerprint="definition",
        schema_fingerprint="schema",
        source_fingerprint="source",
    )
    request = SimpleNamespace(
        limit=2,
        seed=7,
        sites=("PokerStars",),
        date_from="2026-01-01",
        date_to=None,
        variant=None,
        stakes=None,
        kinds=("cash",),
    )
    metadata = live._cohort_metadata(extraction, request)
    assert metadata["pt4_version"] == "4.1"
    assert metadata["definition_fingerprint"] == "definition"
    assert metadata["schema_fingerprint"] == "schema"
    assert metadata["source_fingerprint"] == "source"
    assert metadata["sites"] == ["PokerStars"]
    assert metadata["date_from"] == "2026-01-01"
    assert metadata["kinds"] == ["cash"]


def _fixture():
    bridge = [
        {
            "cohort_key_hmac": "private-key-1",
            "hand_anon": "h1",
            "player_anon": "p1",
            "pt4_hand_id": "10",
            "pt4_player_id": "20",
            "site_key": "site",
        },
        {
            "cohort_key_hmac": "private-key-2",
            "hand_anon": "h2",
            "player_anon": "p1",
            "pt4_hand_id": "11",
            "pt4_player_id": "20",
            "site_key": "site",
        },
    ]
    pt4 = [{"cohort_key_hmac": "private-key-1", "position": "9"}, {"cohort_key_hmac": "private-key-2", "position": "8"}]
    fpdb = [
        {
            "cohort_key_hmac": key,
            "position": position,
            "street0VPI": "1",
            "street0VPIChance": "1",
            "street0Aggr": "0",
            "street0AggrChance": "1",
            "street0_3BDone": "0",
            "street0_3BChance": "0",
        }
        for key, position in (("private-key-1", "S"), ("private-key-2", "B"))
    ]
    counts = {
        metric: {
            (10, 20): NativeCashPlayerHandCounters(event, opportunity, ()),
            (11, 20): NativeCashPlayerHandCounters(event, opportunity, ()),
        }
        for metric, event, opportunity in (("vpip", 1, 1), ("pfr", 0, 1), ("3bet", 0, 0))
    }
    projection = NativeCashPlayerProjectionResult(2, 2, "on", "on", {}, True, counts)
    return bridge, pt4, fpdb, projection


def test_assembly_binds_native_rows_and_reports_blinds_without_private_keys() -> None:
    report = live.assemble_top20(*_fixture())
    assert report["selected_player_count"] == 1
    assert report["position_mapping"]["matched_code_rows"] == 2
    player = report["players"][0]
    assert set(player["positions"]) == {"SB", "BB"}
    assert player["overall"]["vpip"]["pt4_numerator"] == 2
    assert player["overall"]["pfr"]["fpdb_denominator"] == 2
    assert player["overall"]["three_bet"]["exact_fraction_agreement"] is None
    assert "private-key" not in json.dumps(report)
    assert report["certification_status"] == "DECISION_REVIEW_REQUIRED"


def test_assembly_rejects_missing_native_rows_and_unmatched_bridge() -> None:
    bridge, pt4, fpdb, projection = _fixture()
    projection.player_hand_counters["vpip"].pop((10, 20))
    with pytest.raises(ValueError):
        live.assemble_top20(bridge, pt4, fpdb, projection)
    bridge, pt4, fpdb, projection = _fixture()
    with pytest.raises(ValueError):
        live.assemble_top20(bridge, pt4[:-1], fpdb, projection)


def test_position_disagreement_is_unmapped() -> None:
    assert live._position("9", "B") == "UNMAPPED"
    assert live._position("0", "0") == "BTN"
    assert live._position("3", "3") == "BTN-3"


def test_unverified_semantics_do_not_certify_raw_differences() -> None:
    bridge, pt4, fpdb, projection = _fixture()
    fpdb[0]["street0VPI"] = "0"
    report = live.assemble_top20(bridge, pt4, fpdb, projection)
    result = report["players"][0]["overall"]["vpip"]
    assert result["event_status"] == "UNRESOLVED"
    assert result["statistical_discrepancy"] is None
    assert result["discrepancy_class"] == "RAW_EVENT_DIFFERENCE_UNVERIFIED"
    assert result["decision_classes"]["RAW_EVENT_DIFFERENCE_UNVERIFIED"] == 1
    assert report["decision_differences"][0]["hand"] == "H0001"
    assert report["decision_differences"][0]["position"] == "SB"
    assert set(report["decision_differences"][0]["action_context"].values()) == {"UNAVAILABLE"}


def test_no_tty_never_prompts(monkeypatch, tmp_path) -> None:
    class NoTty:
        @staticmethod
        def isatty():
            return False

    monkeypatch.setattr(live.sys, "stdin", NoTty())
    monkeypatch.setattr(live.getpass, "getpass", lambda *_args: pytest.fail("unexpected prompt"))
    stream = io.StringIO()
    monkeypatch.setattr(live.sys, "stdout", stream)
    assert live.main(["--output-dir", str(tmp_path / "new")]) == 5
    assert json.loads(stream.getvalue())["status"] == "INTERACTIVE_TTY_REQUIRED"
    assert not (tmp_path / "new").exists()
