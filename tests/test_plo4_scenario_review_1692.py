"""Local scenario binding and refusal controls for #1692."""

import copy
import json
from pathlib import Path

import pytest

from fpdb_3_legacy.plo4_scenario_review import (
    MAX_BUNDLE_BYTES,
    ScenarioRefusal,
    canonical_digest,
    load_scenario,
    project_scenario_prefix,
)

FIXTURE = Path(__file__).parent / "fixtures/plo4_closing_1282.json"


@pytest.fixture
def public():
    return json.loads(FIXTURE.read_text())["decisions"][0]


def bundle_for(public):
    prefix = project_scenario_prefix(public)
    digest = canonical_digest(prefix)
    model = {
        "schema": "closing-plo4-model/v1",
        "prefix_sha256": digest,
        "revision": "synthetic/1",
        "units": "BB",
        "conditioning": "at_node_posterior",
        "payoff": "high_only",
        "rake": {"fraction": "0", "cap": "0"},
        "joint_deals": [{"live": ["AhKhQdJc", "AcAdAsKc"], "folded": ["2c3c4c5c"], "weight": "1"}],
    }
    trace = {
        "schema": "closing-plo4-trace/v1",
        "decision_key": prefix["decision_key"],
        "prefix_sha256": digest,
        "model_sha256": canonical_digest(model),
        "model_revision": "synthetic/1",
        "status": "ok",
        "binding": {"units": "BB", "gross_pot": "109.6", "call_price": "20.2"},
        "coverage": {"coverage": {"complete": True}, "legal_joint_deals": 1, "compatible_mass": 1},
    }
    local = {
        "units": "BB",
        "conditioning": "at_node_posterior",
        "payoff": "high_only",
        "ev_kind": "conditional_action",
        "street": "flop",
        "actor": 0,
        "input_mode": "joint_deals",
        "live_seat_count": 2,
        "board": public["board"],
        "coverage": {"complete": True},
        "legal_joint_deals": 1,
        "compatible_mass": 1,
        "pot": 109.6,
        "call_price": 20.2,
        "net_pot_after_call": 129.8,
        "actor_equity": 0.2,
        "call_ev_bb": 5.76,
    }
    result = {
        "schema": "pe-plo4-flop-call-ev/v1",
        "status": "ok",
        "strategy_certification": None,
        "model_sha256": canonical_digest(model),
        "prefix_sha256": digest,
        "local_result": local,
    }
    return {"schema": "fpdb-plo4-review-bundle/v1", "model": model, "trace": trace, "result": result}


def test_projected_prefix_and_valid_result(public, tmp_path):
    prefix = project_scenario_prefix(public)
    assert prefix["actor"] == "s2"
    assert prefix["seats"][1]["status"] == "folded"
    assert len(prefix["preflop_actions"]) == 5
    assert len(prefix["actions"]) == 5
    path = tmp_path / "scenario.json"
    path.write_text(json.dumps(bundle_for(public)))
    review = load_scenario(path, public)
    assert float(review.call_bb) == 20.2
    assert review.call_ev_bb == 5.76
    assert review.model_revision == "synthetic/1"


@pytest.mark.parametrize("field", ["board", "hero_cards", "gross_pot_cents", "to_call_cents"])
def test_stale_or_changed_facts_are_rejected(public, tmp_path, field):
    path = tmp_path / "scenario.json"
    path.write_text(json.dumps(bundle_for(public)))
    changed = copy.deepcopy(public)
    if isinstance(changed[field], list):
        changed[field][0] = "Ac"
    else:
        changed[field] += 1
    with pytest.raises(ScenarioRefusal):
        load_scenario(path, changed)


def test_unpriced_or_inconsistent_result_is_rejected(public, tmp_path):
    path = tmp_path / "scenario.json"
    bundle = bundle_for(public)
    bundle["trace"]["status"] = "abstained"
    path.write_text(json.dumps(bundle))
    with pytest.raises(ScenarioRefusal, match="unpriced_result"):
        load_scenario(path, public)
    bundle = bundle_for(public)
    bundle["result"]["local_result"]["call_ev_bb"] = 0
    path.write_text(json.dumps(bundle))
    with pytest.raises(ScenarioRefusal, match="inconsistent_result"):
        load_scenario(path, public)


@pytest.mark.parametrize(("status", "reason"), [("abstained", "unpriced_result"), ("ok", "missing_result")])
def test_missing_numeric_result_is_reported_without_inventing_ev(public, tmp_path, status, reason):
    bundle = bundle_for(public)
    bundle["trace"]["status"] = status
    del bundle["result"]
    path = tmp_path / "scenario.json"
    path.write_text(json.dumps(bundle))
    with pytest.raises(ScenarioRefusal, match=reason):
        load_scenario(path, public)


def test_result_must_remain_bound_to_the_evaluated_model(public, tmp_path):
    bundle = bundle_for(public)
    bundle["model"]["joint_deals"][0]["weight"] = "2"
    bundle["trace"]["model_sha256"] = canonical_digest(bundle["model"])
    path = tmp_path / "scenario.json"
    path.write_text(json.dumps(bundle))
    with pytest.raises(ScenarioRefusal, match="result_binding_mismatch"):
        load_scenario(path, public)


@pytest.mark.parametrize(("count", "mass"), [(0, 0), (1, 0), (2, 1), (1, 2), (True, 1)])
def test_coverage_must_match_the_validated_model(public, tmp_path, count, mass):
    bundle = bundle_for(public)
    for coverage in (bundle["trace"]["coverage"], bundle["result"]["local_result"]):
        coverage["legal_joint_deals"] = count
        coverage["compatible_mass"] = mass
    path = tmp_path / "scenario.json"
    path.write_text(json.dumps(bundle))
    with pytest.raises(ScenarioRefusal):
        load_scenario(path, public)


def test_size_and_duplicate_fields_are_rejected(public, tmp_path):
    path = tmp_path / "scenario.json"
    path.write_bytes(b" " * (MAX_BUNDLE_BYTES + 1))
    with pytest.raises(ScenarioRefusal, match="oversized_bundle"):
        load_scenario(path, public)
    path.write_text('{"schema":"one","schema":"two"}')
    with pytest.raises(ScenarioRefusal, match="duplicate_field"):
        load_scenario(path, public)
