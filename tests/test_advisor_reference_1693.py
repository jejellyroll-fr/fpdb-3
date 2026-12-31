"""Synthetic v2 PreflopAdvisor responses for the verified FPDB export."""

import os
import subprocess
import sys
from copy import deepcopy
from decimal import Decimal as D

import pytest

from fpdb_3_legacy.research_advisor_reference import (
    AdvisorRake,
    _source_matches,
    read_advisor_response,
    references_from_advisor,
)
from fpdb_3_legacy.research_matched_frequency import (
    ActionDescriptor,
    DecisionRules,
    compare_matched_frequency,
    observed_from_export,
)
from tests.test_research_preflop_opportunities import built_export

LEGAL = (ActionDescriptor("Fold"), ActionDescriptor("Call"),
         ActionDescriptor("Raise", D(3)), ActionDescriptor("Raise", D(4)))
RAKE = AdvisorRake(D(5), D(3), "bb", "test")


def rules(_facts):
    return DecisionRules(LEGAL, "test")


def fixture():
    export = built_export()
    observed = observed_from_export(export.document, export.manifest, rules_for=rules)
    rows = []
    for index, item in enumerate(observed):
        ctx = item.context
        review = next(d["review"] for d in export.document["decisions"]
                      if (d["hand_id"], d["action_index"]) == (ctx.hand_id, ctx.action_index))
        eligible = index < 2
        labels = ("Fold", "Call", "R3", "R4")
        descriptors = [{"action": label, "kind": action.kind,
                        "to_bb": str(action.amount) if action.amount is not None else None}
                       for label, action in zip(labels, LEGAL, strict=True)]
        probability = D("0.2") if index == 0 else D("0.8")
        chosen = "R3" if index == 0 else "R4"
        rows.append({
            "row_reference": ctx.row_ref, "action_index": ctx.action_index, "generation": "generation",
            "context_id": "context", "compatibility": "exact" if eligible else "unmatched",
            "frequency_eligible": eligible, "ev_eligible": False, "exclusion_reason": None if eligible else "no_node",
            "chosen_action": chosen if eligible else None,
            "action_descriptors": descriptors if eligible else [],
            "actions": [{"action": label, "probability": str(
                probability if label == chosen else 1 - probability if label == "Fold" else 0
            )} for label in labels] if eligible else [],
            "source_context": {
                "game": "PLO", "seats": ["UTG", "MP", "CO", "BU", "SB", "BB"],
                "stack_bb": review["effective_stack_bb"], "ante_bb": review["ante_bb"],
                "actor": ctx.actor, "prefix": [[a["seat"], a["action"]] for a in review["actions"]
                                                if a["index"] < ctx.action_index],
                "rake": {"percent": 5, "cap": 3, "cap_unit": "bb", "profile": "test"},
            } if eligible else None,
        })
    response = {
        "schema": "preflopadvisor.fpdb-frequency-reference", "schema_version": 2,
        "source_manifest_digest": export.manifest["content_hash"],
        "weighting": "one-per-exact-frequency-eligible-observed-decision",
        "counts": {"submitted": 3, "exact": 2, "approximate": 0, "unmatched": 1,
                   "frequency_eligible": 2, "ev_eligible": 0},
        "rows": rows,
    }
    return export, response


def read(export, response):
    return references_from_advisor(export.document, export.manifest, response, rules_for=rules,
                                   rake_for=lambda _ctx: RAKE, generation="generation", context_id="context")


def test_v2_round_trip_reordered_and_unmatched():
    export, response = fixture()
    response["rows"].reverse()
    observed, references = read(export, response)
    result = compare_matched_frequency(observed, references, manifest_digest=export.manifest["content_hash"],
                                       generation="generation", target="Raise")
    assert result.matched_count == 2 and result.expected_count == 1
    assert result.matched_rate == 1 and result.expected_rate == D("0.5") and result.delta == D("0.5")
    assert result.exclusions == {"advisor_no_node": 1}


def test_exact_reference_requires_uniform_stacks_and_standard_blinds():
    export, response = fixture()
    observed = observed_from_export(export.document, export.manifest, rules_for=rules)
    ctx = observed[0].context
    review = deepcopy(next(d["review"] for d in export.document["decisions"]
                           if (d["hand_id"], d["action_index"]) == (ctx.hand_id, ctx.action_index)))
    source = response["rows"][0]["source_context"]
    assert _source_matches(source, review, ctx, RAKE)
    review["players"][0]["stack_bb"] = "25"
    assert not _source_matches(source, review, ctx, RAKE)
    review["players"][0]["stack_bb"] = source["stack_bb"]
    review["blinds"]["sb_bb"] = "0.4"
    assert not _source_matches(source, review, ctx, RAKE)


@pytest.mark.parametrize("change", ["digest", "generation", "duplicate", "index", "bool_index", "eligibility",
                                   "counts", "sizing", "chosen"])
def test_reject_inconsistent_response(change):
    export, response = fixture()
    row = response["rows"][0]
    if change == "digest":
        response["source_manifest_digest"] = "other"
    elif change == "generation":
        row["generation"] = "old"
    elif change == "duplicate":
        response["rows"].append(deepcopy(row))
    elif change == "index":
        row["action_index"] += 1
    elif change == "bool_index":
        row["action_index"] = True
    elif change == "eligibility":
        row["frequency_eligible"] = 1
    elif change == "counts":
        response["counts"]["exact"] = 3
    elif change == "sizing":
        row["action_descriptors"][2]["to_bb"] = "4"
    else:
        row["chosen_action"] = "Call"
    with pytest.raises(ValueError):
        read(export, response)


@pytest.mark.parametrize("field,value", [("actor", "BB"), ("stack_bb", 50), ("ante_bb", 1),
                                         ("prefix", []), ("game", "NLH")])
def test_incompatible_source_stays_unmatched(field, value):
    export, response = fixture()
    response["rows"][0]["source_context"][field] = value
    observed, references = read(export, response)
    result = compare_matched_frequency(observed, references, manifest_digest=export.manifest["content_hash"],
                                       generation="generation", target="Raise")
    assert result.matched_count == 1 and result.exclusions["incompatible_context"] == 1


def test_incomplete_vector_never_contributes():
    export, response = fixture()
    response["rows"][0]["actions"].pop()
    observed, references = read(export, response)
    result = compare_matched_frequency(observed, references, manifest_digest=export.manifest["content_hash"],
                                       generation="generation", target="Raise")
    assert result.matched_count == 1 and result.exclusions["incomplete_strategy"] == 1


def test_raise_prefix_requires_the_same_size():
    from fpdb_3_legacy.research_advisor_reference import _prefix_matches

    review = {"actions": [{"index": 0, "seat": "BU", "action": "Raise", "to_bb": 3.5}]}
    assert _prefix_matches([["BU", "Raise3.5"]], review, 1)
    assert not _prefix_matches([["BU", "Raise4"]], review, 1)
    assert not _prefix_matches([["BU", "Raise"]], review, 1)


def test_local_reader_rejects_duplicate_and_nonfinite_json(tmp_path, monkeypatch):
    from fpdb_3_legacy import research_advisor_reference as adapter

    path = tmp_path / "response.json"
    for data in ('{"key": 1, "key": 2}', '{"value": NaN}'):
        path.write_text(data, encoding="utf-8")
        with pytest.raises(ValueError):
            read_advisor_response(path)
    monkeypatch.setattr(adapter, "MAX_REFERENCE_BYTES", 3)
    with pytest.raises(ValueError, match="size limit"):
        read_advisor_response(path)


def test_real_advisor_three_spot_export_when_available(tmp_path):
    source = os.environ.get("FPDB_TEST_ADVISOR_SOURCE")
    if not source:
        pytest.skip("set FPDB_TEST_ADVISOR_SOURCE to a prepared PreflopAdvisor checkout")
    script = """
import sys
from pathlib import Path
from tests.test_fpdb_three_spot_reference import three_spot_reference
root = Path(sys.argv[1])
_, _, _, generation = three_spot_reference.__wrapped__(root)
(root / "generation.txt").write_text(generation)
"""
    environment = dict(os.environ)
    environment.pop("PYTHONPATH", None)
    subprocess.run([sys.executable, "-c", script, str(tmp_path)], cwd=source, env=environment,  # nosec B603  # nosemgrep
                   check=True, capture_output=True)
    import json

    document = json.loads((tmp_path / "opportunities.json").read_text(encoding="utf-8"))
    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    response = read_advisor_response(tmp_path / "reference.json")
    generation = (tmp_path / "generation.txt").read_text(encoding="utf-8")

    def provider_rules(facts):
        if facts["position"] == "BB":
            sizes = (D("10.5"),)
        elif any(a["action"] == "Call" for a in facts["prefix"]):
            sizes = (D(4),)
        else:
            sizes = (D(3), D("3.5"))
        return DecisionRules(tuple(ActionDescriptor("Raise", size) for size in sizes) +
                             (ActionDescriptor("Call"), ActionDescriptor("Fold")), "test")

    observed, references = references_from_advisor(
        document, manifest, response, rules_for=provider_rules, rake_for=lambda _ctx: RAKE,
        generation=generation, context_id=response["rows"][0]["context_id"],
    )
    result = compare_matched_frequency(observed, references, manifest_digest=manifest["content_hash"],
                                       generation=generation, target="Raise")
    assert result.matched_count == 3 and result.expected_count == D("1.6")
