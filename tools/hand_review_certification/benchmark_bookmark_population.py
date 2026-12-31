"""Alternate the old and current bookmark filters on a disposable viewer fixture."""

import argparse
import json
from pathlib import Path

from tools.hand_review_certification.harness import use_repo
from tools.hand_review_certification.measure import _load_operation
from tools.hand_review_certification.operations import FILTER_SPECS, Runner, set_filter


def previous_clauses(filters, placeholder="%s"):
    """The former correlated predicates for the four untagged review states."""
    marked = filters.get("marked", "all")
    review = filters.get("review", "all")
    if filters.get("tag_ids"):
        raise ValueError("This benchmark covers untagged states only")
    clauses, params = [], []
    prefix = ("EXISTS (SELECT 1 FROM HandBookmarks bk WHERE bk.handId = h.id "
              "AND bk.siteId = gt.siteId AND bk.siteHandNo = h.siteHandNo")
    if marked == "marked":
        clauses.append(prefix + ")")
    if review != "all":
        clauses.append(prefix + " AND bk.reviewStatus = " + placeholder + ")")
        params.append(review)
    return clauses, tuple(params)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--fixture", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=20)
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be positive")
    use_repo(args.repo)
    from fpdb_3_legacy.hand_bookmark_filters import build_bookmark_clauses  # noqa: PLC0415

    runner = Runner(args.repo, args.fixture, args.out.parent, "bookmark", args.repeats)
    samples = []
    for spec in FILTER_SPECS[:4]:
        session = runner.session("cash", 100)
        try:
            set_filter(session.viewer, spec)
            expected = None
            for repeat in range(args.repeats):
                variants = [("old", previous_clauses), ("new", build_bookmark_clauses)]
                if repeat % 2:
                    variants.reverse()
                for label, function in variants:
                    session.module.build_bookmark_clauses = function
                    result = runner.record(
                        session, "cash_full_load", lambda session=session: _load_operation(session),
                        repeat=repeat, spec=spec, connection="warm", cache="fresh", page_size=100, page="first",
                    )
                    digest = result["ids_sha256"]
                    if expected is None:
                        expected = digest
                    if not result["rendered_ids_match"] or digest != expected:
                        raise RuntimeError("Population or rendered rows differ")
                    samples.append({key: result[key] for key in
                                    ("filter", "repeat", "wall_ms", "ids_sha256", "population_count")}
                                   | {"variant": label})
        finally:
            session.close(runner.app)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps({"revision": runner.revision, "samples": samples}, indent=2) + "\n",
                        encoding="utf-8")


if __name__ == "__main__":
    main()
