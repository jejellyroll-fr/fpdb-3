"""Opt-in cross-project check against a local poker-eval checkout and binary."""

import json
import os
import subprocess
import sys
from fractions import Fraction
from pathlib import Path

import pytest

from fpdb_3_legacy.plo4_scenario_review import canonical_digest, load_scenario, project_scenario_prefix
from tests.test_plo4_scenario_review_1692 import FIXTURE, bundle_for


@pytest.mark.parametrize(("opponent", "sign"), [("2d3d4s5s", 1), ("KcKdAdTd", -1)])
def test_native_adapter_on_fpdb_synthetic_prefix(tmp_path, opponent, sign):
    root = os.environ.get("FPDB_1692_POKER_EVAL_ROOT")
    binary = os.environ.get("FPDB_1692_POKER_EVAL_BINARY")
    if not root or not binary:
        pytest.skip("Set the local poker-eval checkout and evaluator binary paths")
    public = json.loads(FIXTURE.read_text())["decisions"][0]
    path = evaluate_bundle(public, opponent, tmp_path, root, binary)
    review = load_scenario(path, public)
    bundle = json.loads(path.read_text())
    assert review.model_revision == bundle["model"]["revision"] == bundle["trace"]["model_revision"]
    assert review.model_sha256 == canonical_digest(bundle["model"]) == bundle["result"]["model_sha256"]
    assert review.gross_pot_bb == Fraction(public["gross_pot_cents"], public["big_blind_cents"])
    assert review.call_bb == Fraction(public["to_call_cents"], public["big_blind_cents"])
    assert 0 <= review.equity <= 1
    assert review.call_ev_bb * sign > 0


def evaluate_bundle(public, opponent, tmp_path, root, binary):
    """Run the explicitly configured offline evaluator on a synthetic prefix."""
    prefix = project_scenario_prefix(public)
    model = bundle_for(public)["model"]
    model["joint_deals"][0]["live"][1] = opponent
    assert model["prefix_sha256"] == canonical_digest(prefix)
    prefix_path, model_path, output = tmp_path / "prefix.json", tmp_path / "model.json", tmp_path / "output"
    prefix_path.write_text(json.dumps(prefix))
    model_path.write_text(json.dumps(model))
    subprocess.run(  # noqa: S603  # nosec B603  # nosemgrep - explicitly configured local test dependencies
        [  # nosemgrep
            sys.executable,
            "-m",
            "research.plo4_flop_call_ev.prefix_adapter",
            "--prefix",
            str(prefix_path),
            "--model",
            str(model_path),
            "--evaluator",
            str(Path(binary).resolve()),
            "--output-dir",
            str(output),
        ],
        cwd=root,
        check=True,
        timeout=120,
    )
    bundle = {
        "schema": "fpdb-plo4-review-bundle/v1",
        "model": model,
        "trace": json.loads((output / "trace.json").read_text()),
        "result": json.loads((output / "result.json").read_text()),
    }
    # Record the inputs alongside the result at evaluation time.
    bundle["result"]["model_sha256"] = canonical_digest(model)
    bundle["result"]["prefix_sha256"] = canonical_digest(prefix)
    path = tmp_path / "bundle.json"
    path.write_text(json.dumps(bundle))
    review = load_scenario(path, public)
    assert review.model_sha256 == canonical_digest(model)
    return path
