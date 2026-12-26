"""Export observed results alongside independently annotated Wave 9 inputs."""

import argparse
import csv
import hashlib
import runpy
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.research_draw_advantage import DrawRuleProfile, run_draw_advantage_research
from tests.helpers.analytics_golden import build_config
from tests.helpers.wave9_native_fixture import anonymize_native_draw_fixture

oracle = runpy.run_path("tests/test_wave9_statistical_oracle.py")
fixture = oracle["FIXTURE"]
SOURCE_HASH = hashlib.sha256(fixture.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
native = Path("tests/fixtures/hands/pokerstars/draw/triple_draw.txt")
NATIVE_HASH = hashlib.sha256(native.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
expected_reasons = {
    "O09": "opponent_round_unknown_or_mismatched",
    "F04": "raise_not_legal",
    "F05": "bettor_round_unknown_or_mismatched",
    "R04": "unknown_raise_eligibility",
    "C04": "unknown_raise_eligibility",
    "M07": "draw_missing",
    "M10": "draw_round_unknown_or_mismatched",
}
records = []
for row in oracle["rows"]():
    actual = oracle["observed"](row)
    case = row["case_id"]
    matrix = row["metric"] == "matrix"
    expected = {key: int(row[key]) for key in ("numerator", "denominator", "unknown", "unsupported")}
    matches = (actual["category"] == row["category"] and actual["pair_cells"] == int(row["pair_cells"])
               and actual["decision_count"] == 1) if matrix else all(actual[k] == v for k, v in expected.items())
    if not matches:
        raise ValueError(f"{case}: count mismatch {actual}")
    if (actual.get("reason") or "") != expected_reasons.get(case, ""):
        raise ValueError(f"{case}: exclusion mismatch {actual.get('reason')}")
    records.append({
        "case_id": case, "source_kind": "synthetic_robustness" if case in expected_reasons else "synthetic",
        "source_ref": str(fixture), "source_sha256": SOURCE_HASH, "room": "synthetic",
        "variant": row["variant"], "hand_id": "synthetic-" + case, "player": "Hero", "street": 3,
        "action_no": 12, "draw_round": 2, "hero_count": row["hero"], "opponent_evidence": row["opponents"],
        "round_evidence": row["rounds"], "legal_rights": row["can_raise"], "metric": row["metric"],
        "action": row["action"], **{"expected_" + k: v for k, v in expected.items()},
        **{"actual_" + k: actual.get(k, "") for k in expected},
        "expected_category": row["category"], "actual_category": actual.get("category", ""),
        "expected_pair_cells": row["pair_cells"], "actual_pair_cells": actual.get("pair_cells", ""),
        "expected_exclusion": expected_reasons.get(case, ""), "actual_exclusion": actual.get("reason") or "",
        "comparison": "MATCH" if matches else "MISMATCH",
    })

with TemporaryDirectory(prefix="fpdb-wave9-native-oracle-") as temp:
    config = build_config(Path(temp))
    params = config.get_db_parameters()
    NATIVE_DB_PATH = str(Path(temp) / "oracle.sqlite3")
    params.update({"db-host": "localhost", "db-server": "sqlite", "db-port": 5432, "db-name": NATIVE_DB_PATH,
                   "db-user": "test", "db-password": "test", "db-backend": 4,
                   "db-databaseName": NATIVE_DB_PATH, "db-path": ""})
    setattr(config, "get_db_parameters", lambda: params)
    db = Database(config)
    try:
        db.recreate_tables()
        importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
        importer.database = db
        anonymized = Path(temp) / "anonymized.txt"
        anonymize_native_draw_fixture(native, anonymized)
        importer.addImportFile(str(anonymized), "PokerStars")
        if importer.runImport()[0] != 1:
            raise AssertionError("Native fixture import failed")
        profile = DrawRuleProfile("wave9-synthetic-cap-v1", {0: Decimal("0.10"), 1: Decimal("0.10"),
                                                            2: Decimal("0.20"), 3: Decimal("0.20")}, 4)
        report = run_draw_advantage_research(db, {"game": ["27_3draw"]},
                                             load_hand=lambda key: hand_factory(key, config, db),
                                             rule_profile_for_hand=lambda _hand: profile)
        # Hand annotated from SECOND DRAW in the source text.
        for player, action_no, metric, hero, opponents, n, d, state in (
            ("P4", 23, "bet_draw_disadvantage", 1, "P5:0", 1, 1, "eligible"),
            ("P5", 24, "raise_pat_vs_draw", 0, "P4:1", 0, 0, "unsupported"),
        ):
            actual = next(row for row in report.decision_ledger
                          if (row["player_id"], row["action_no"], row["metric"]) == (player, action_no, metric))
            actual_n, actual_d = int(actual["numerator"] is True), int(actual["state"] == "eligible")
            expected_reason = "unsupported_raise_not_legal" if state == "unsupported" else ""
            if (actual_n, actual_d, actual["state"], actual["reason"] or "") != (n, d, state, expected_reason):
                raise AssertionError(f"Native decision mismatch at action {action_no}")
            records.append({
                "case_id": f"N{action_no}", "source_kind": "repository_native", "source_ref": str(native),
                "source_sha256": NATIVE_HASH, "room": "PokerStars", "variant": "27_3draw", "hand_id": 990000000023,
                "player": player, "street": 2, "action_no": action_no, "draw_round": 2, "hero_count": hero,
                "opponent_evidence": opponents, "round_evidence": "2", "legal_rights": "synthetic cap v1",
                "metric": metric, "action": "bets" if action_no == 23 else "calls",
                "expected_numerator": n, "expected_denominator": d, "expected_unknown": 0,
                "expected_unsupported": int(state == "unsupported"), "actual_numerator": actual_n,
                "actual_denominator": actual_d, "actual_unknown": int(actual["state"] == "unknown"),
                "actual_unsupported": int(actual["state"] == "unsupported"), "expected_category": "",
                "actual_category": "", "expected_pair_cells": "", "actual_pair_cells": "",
                "expected_exclusion": "unsupported_raise_not_legal" if state == "unsupported" else "",
                "actual_exclusion": actual["reason"] or "", "comparison": "MATCH",
            })
    finally:
        db.disconnect()

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--output", required=True, type=Path)
out = parser.parse_args().output
with out.open("w", newline="", encoding="utf-8") as target:
    writer = csv.DictWriter(target, fieldnames=records[0].keys(), lineterminator="\n")
    writer.writeheader()
    writer.writerows(records)
print(f"Exported {len(records)} independently annotated decisions to {out}")
for record in records:
    if record["expected_exclusion"] != record["actual_exclusion"]:
        print(record["case_id"], "expected", record["expected_exclusion"], "actual", record["actual_exclusion"])
