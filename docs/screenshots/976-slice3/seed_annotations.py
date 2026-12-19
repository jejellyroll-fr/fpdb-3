"""Seed deterministic Hand Review annotations into the disposable QA demo."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
import tempfile
from pathlib import Path

REPO = Path("/tmp/wt976c")
DEMO = Path("/tmp/fpdb976-visual/demo")
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tools"))
sys.path.insert(0, str(REPO / ".agents/skills/fpdb-visual-qa/scripts"))

from PySide6.QtWidgets import QApplication  # noqa: E402
from fpdb_3_legacy import SQL, GuiHandViewer, GuiTourHandViewer  # noqa: E402
from fpdb_3_legacy.Configuration import Config  # noqa: E402
from fpdb_3_legacy.Database import Database  # noqa: E402
from fpdb_3_legacy.ThemeManager import ThemeManager  # noqa: E402
from fpdb_3_legacy.hand_bookmarks import HandBookmarkRepository  # noqa: E402
from tools.hand_review_certification.fixture import TAG_NAMES, clone_file  # noqa: E402
from tools.hand_review_certification.harness import close_viewer, make_config  # noqa: E402
import capture_wiki_screenshots as wiki  # noqa: E402


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def filtered_population(app: QApplication, kind: str) -> list[int]:
    """The IDs the real default sidebar returns, before any hand is painted."""
    with tempfile.TemporaryDirectory(prefix="fpdb976-seed-population-") as temporary:
        root = Path(temporary)
        cloned = root / "fixture.sqlite3"
        clone_file(DEMO / "demo.db3", cloned)
        config = make_config(DEMO, cloned, root / "config")
        sql = SQL.Sql(db_server="sqlite")
        window = wiki.make_stub_window(config, sql)
        if kind == "cash":
            viewer = GuiHandViewer.GuiHandViewer(config, sql, window)
        else:
            viewer = GuiTourHandViewer.TourHandViewer(config, sql, window)
        ids = [int(value) for value in viewer.get_hand_ids_from_date_range(*viewer.filters.getDates())]
        close_viewer(viewer, viewer.db, app)
        window.close()
        window.deleteLater()
        app.processEvents()
        return ids


def main() -> None:
    database_path = DEMO / "demo.db3"
    before = sha256(database_path)
    app = QApplication.instance() or QApplication([])
    ThemeManager().set_qt_material_theme("dark_teal.xml", save=False, apply_to_ui=True)
    cash = filtered_population(app, "cash")[:120]
    tournament = filtered_population(app, "tournament")[:40]
    # Make repeated runs idempotent in this disposable database only.
    connection = sqlite3.connect(database_path)
    connection.execute("DELETE FROM HandBookmarkTags")
    connection.execute("DELETE FROM HandBookmarks")
    connection.execute("DELETE FROM HandTags WHERE origin = 'user'")
    connection.commit()
    connection.close()
    config = Config(file=str(DEMO / "HUD_config.xml"))
    database = Database(config)
    repository = HandBookmarkRepository(database)
    cursor = database.get_cursor()
    for name in TAG_NAMES:
        repository.create_tag(name)
    for hands in (cash, tournament):
        for index, hand_id in enumerate(hands):
            repository.mark(hand_id)
            repository.set_note(hand_id, f"private synthetic visual note {hand_id}" if index % 3 == 0 else "")
            repository.set_review_status(hand_id, "reviewed" if index % 2 == 0 else "unreviewed")
            count = len(TAG_NAMES) if index == 0 else index % 12
            for name in TAG_NAMES[:count]:
                repository.assign_tag(hand_id, name)
    cursor.execute("SELECT COUNT(*) FROM HandBookmarks")
    bookmarks = int(cursor.fetchone()[0])
    cursor.execute("SELECT COUNT(*) FROM HandTags")
    tags = int(cursor.fetchone()[0])
    cursor.execute(
        "SELECT COUNT(*) FROM (SELECT bookmarkId FROM HandBookmarkTags GROUP BY bookmarkId HAVING COUNT(*) > 8)"
    )
    overflow = int(cursor.fetchone()[0])
    cursor.execute("SELECT handId FROM HandBookmarks ORDER BY handId LIMIT 1")
    first_annotated = int(cursor.fetchone()[0])
    database.close_connection()
    manifest = {
        "synthetic": True,
        "source": "tools/make_demo_workspace.py --hands 2000 --seed 42",
        "seed_script": "seed_annotations.py",
        "selection_order": "real viewer get_hand_ids_from_date_range with the default sidebar filters",
        "tag_names_requested": list(TAG_NAMES),
        "cash_hands_annotated": len(cash),
        "tournament_hands_annotated": len(tournament),
        "first_cash_hand_ids": cash[:12],
        "first_tournament_hand_ids": tournament[:12],
        "bookmarks": bookmarks,
        "tags": tags,
        "overflow_bookmarks": overflow,
        "first_annotated_hand_id": first_annotated,
        "overflow_hand_ids": {"cash": cash[0], "tournament": tournament[0]},
        "database_sha256_before": before,
        "database_sha256_after": sha256(database_path),
    }
    Path("/tmp/fpdb976-visual/annotations-manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(json.dumps(manifest, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
