"""Record effective application import paths for each measured checkout."""

from __future__ import annotations

import json
import sys
from pathlib import Path

CANDIDATE = Path("/tmp/wt976c")
sys.path.insert(0, str(CANDIDATE))
from tools.hand_review_certification.harness import use_repo  # noqa: E402


def main() -> None:
    output = {}
    for label, repo in (
        ("baseline", Path("/tmp/wt976c-base")),
        ("parent", Path("/tmp/wt976c-parent")),
        ("control", Path("/tmp/wt976c-control")),
        ("candidate", Path("/tmp/wt976c-candidate-base")),
        ("control_repeat", Path("/tmp/wt976c-control")),
    ):
        for name in list(sys.modules):
            if name == "fpdb_3_legacy" or name.startswith("fpdb_3_legacy."):
                del sys.modules[name]
        use_repo(repo)
        cash = __import__("fpdb_3_legacy.GuiHandViewer", fromlist=["GuiHandViewer"])
        tournament = __import__("fpdb_3_legacy.GuiTourHandViewer", fromlist=["TourHandViewer"])
        output[label] = {
            "requested_repo": str(repo),
            "effective_sys_path_first": sys.path[0],
            "cash_module": cash.__file__,
            "tournament_module": tournament.__file__,
            "cash_has_bounded_annotations": hasattr(cash.GuiHandViewer, "_load_annotations"),
            "tournament_class_annotation_column": hasattr(tournament.TourHandViewer, "annotation_column"),
            "tournament_probe_note": "annotation_column is an instance attribute; raw metadata measurements exercise it",
        }
    path = Path("/tmp/fpdb976-final/import-provenance.json")
    path.write_text(json.dumps(output, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(output, indent=2))


if __name__ == "__main__":
    main()
