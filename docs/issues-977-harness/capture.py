#!/usr/bin/env python3
"""Deterministic offscreen captures of the Replayer review controls (#977 UX acceptance).

Point QA977_TREE at the tree under test and run the script from anywhere:

    QA977_TREE=<tree> QT_QPA_PLATFORM=offscreen \\
        python <this directory>/capture.py <outdir>

The script changes into QA977_TREE itself, so that tree's code, config and locale/
are used: fpdb_3_legacy.Configuration resolves HUD_config.xml against the current
working directory, and a relative <outdir> is resolved against the directory the
caller ran from, not against the tree.

Theme, language and scale come from the environment, and must be set before the
QApplication exists:

    QA977_THEME=dark_teal.xml   (or light_blue.xml)
    QA977_LOCALE=en             (or fr_FR)
    QT_SCALE_FACTOR=2           (HiDPI; 1 otherwise)

The script is byte-identical for each tree, so a before/after difference comes from
the product code and not from the harness. Nothing is mocked: a real GuiReplayer on
a real imported fixture hand in a throwaway SQLite database.

Each case writes <case>.png (the whole window), <case>--controls.png (the review
controls at native resolution) and one record in manifest.json: window and canvas
geometry, where the review controls sit, their logical sizes, and whether the street
row overflows the window.
"""

from __future__ import annotations

import gettext
import json
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import MagicMock

# The Qt and fpdb_3_legacy imports below must follow the sys.path/os.chdir setup
# that selects the tree under test, so they intentionally sit below it instead of
# at the top of the module.
# pylint: disable=wrong-import-position

TREE = Path(os.environ.get("QA977_TREE", ".")).resolve()
CALLER_CWD = Path.cwd()  # kept so a relative <outdir> still means what the caller meant
sys.path.insert(0, str(TREE))

# Work from inside the tree under test. Configuration.Config(file="HUD_config.xml")
# tests os.path.exists() against the current working directory and falls back to
# defaults when it is not found there, so without this chdir a script run from any
# other directory would silently measure the wrong configuration.
os.chdir(TREE)

from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

FIXTURES = TREE / "tests" / "fixtures" / "hands"

# size label -> (width, height); the device pixel ratio comes from QT_SCALE_FACTOR.
SIZES = {
    "compact": (900, 620),
    "normal": (1400, 900),
    "hidpi": (1800, 1080),
}

# The hands the acceptance additions name: 6-max NLHE, PLO, an MTT and a mixed game.
HANDS = {
    "nlhe6max": ("pokerstars/holdem/cash_nl_6max.txt", "PokerStars"),
    "plo": ("pokerstars/holdem/5card_omaha.txt", "PokerStars"),
    "mtt": ("pokerstars/holdem/tournament_ko.txt", "PokerStars"),
    "mixed": ("pokerstars/mixed/horse.txt", "PokerStars"),
}

TAGS = ("thin value", "bad beat", "river call")


def make_config(work: Path):
    from fpdb_3_legacy.Configuration import Config

    name = "HUD_config.test.xml" if (TREE / "HUD_config.test.xml").exists() else "HUD_config.xml"
    config = Config(file=name)
    db_file = work / "qa977.sqlite"
    params = config.get_db_parameters()
    params.update(
        {
            "db-host": "localhost",
            "db-server": "sqlite",
            "db-port": 5432,
            "db-name": str(db_file),
            "db-user": "qa",
            "db-password": "qa",
            "db-backend": 4,
            "db-databaseName": str(db_file),
            "db-path": "",
        }
    )
    config.get_db_parameters = lambda: params
    return config


def install_theme_and_language(theme: str, locale: str, config) -> None:
    """Draw as the app does at startup: qt-material theme, then the gettext catalogue."""
    from fpdb_3_legacy.localized_formats import set_format_locale
    from fpdb_3_legacy.ThemeManager import ThemeManager

    if not ThemeManager().set_qt_material_theme(theme, save=False, apply_to_ui=True):
        raise SystemExit(f"unknown theme {theme}")
    config.general["ui_language"] = locale
    set_format_locale(locale)
    if locale == "en":
        gettext.NullTranslations().install()
        return
    from fpdb_3_legacy.i18n_compile import ensure_compiled

    ensure_compiled(TREE / "locale")
    gettext.translation("fpdb", str(TREE / "locale"), languages=[locale]).install()


def build_replayer(hand_key: str, config, db, work: Path):
    from fpdb_3_legacy.GuiReplayer import GuiReplayer
    from fpdb_3_legacy.Importer import Importer

    relative, site = HANDS[hand_key]
    source = FIXTURES / relative
    copy = work / source.name
    copy.write_bytes(source.read_bytes())
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = db
    importer.addImportFile(str(copy), site)
    importer.runImport()
    cursor = db.get_cursor()
    cursor.execute("SELECT id FROM Hands ORDER BY id")
    hand_ids = [int(row[0]) for row in cursor.fetchall()]
    if not hand_ids:
        raise SystemExit(f"{hand_key}: the fixture imported no hand")
    widget = GuiReplayer(config, db.sql, MagicMock(), hand_ids, db=db)
    widget.play_hand(0)
    # Importer.__del__ closes the database connection it was given, so the caller
    # keeps the importer alive for as long as it still needs the database.
    return widget, hand_ids[0], importer


def geometry(widget: QWidget, window: QWidget) -> dict:
    top_left = widget.mapTo(window, widget.rect().topLeft())
    return {
        "class": type(widget).__name__,
        "objectName": widget.objectName(),
        "x": top_left.x(),
        "y": top_left.y(),
        "w": widget.width(),
        "h": widget.height(),
        "right": top_left.x() + widget.width(),
        "visible": widget.isVisible(),
    }


def measure(replayer, hand_id: int) -> dict:
    """Everything the acceptance lines ask about, in logical pixels."""
    window = replayer
    pane = replayer.review_pane
    controls = [w for w in pane.findChildren(QWidget) if w.parentWidget() is pane and w.isVisible()]
    street_buttons = [w for w in getattr(replayer, "streetButtons", {}).values() if w.isVisible()]
    row = street_buttons + [pane]
    right_edges = [geometry(w, window)["right"] for w in row]
    pane_box = geometry(pane, window)
    street_boxes = [geometry(w, window) for w in street_buttons]
    pane_centre = pane_box["y"] + pane_box["h"] / 2
    street_centres = [b["y"] + b["h"] / 2 for b in street_boxes]
    return {
        "window": [window.width(), window.height()],
        "dpr": float(window.devicePixelRatioF()),
        "canvas": [replayer.canvas.width(), replayer.canvas.height()],
        "inspector_visible": bool(getattr(replayer, "inspector", None) and replayer.inspector.isVisible()),
        "pane": pane_box,
        "controls": [geometry(w, window) for w in controls],
        "control_sizes": sorted({(g["w"], g["h"]) for g in (geometry(w, window) for w in controls)}),
        "street_row_y": sorted({b["y"] for b in street_boxes}),
        "pane_row_y": pane_box["y"],
        "same_row_as_streets": bool(street_centres) and min(abs(pane_centre - c) for c in street_centres) <= 2,
        "row_right_edge": max(right_edges) if right_edges else 0,
        "overflow_px": (max(right_edges) - window.width()) if right_edges else 0,
        "hand_id": hand_id,
    }


def main() -> int:  # noqa: PLR0915  # linear capture loop: one statement per measurement step
    out = Path(sys.argv[1])
    if not out.is_absolute():
        out = CALLER_CWD / out
    out.mkdir(parents=True, exist_ok=True)
    theme = os.environ.get("QA977_THEME", "dark_teal.xml")
    locale = os.environ.get("QA977_LOCALE", "en")
    scale = float(os.environ.get("QT_SCALE_FACTOR", "1"))

    app = QApplication.instance() or QApplication([])

    records = []
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        config = make_config(root)
        install_theme_and_language(theme, locale, config)
        from fpdb_3_legacy.Database import Database
        from fpdb_3_legacy.hand_bookmarks import HandBookmarkRepository

        db = Database(config)
        db.recreate_tables()
        repo = HandBookmarkRepository(db)
        importers = []
        wanted = [k for k in os.environ.get("QA977_HANDS", "").split(",") if k] or list(HANDS)
        for hand_key in wanted:
            work = root / hand_key
            work.mkdir()
            replayer, hand_id, importer = build_replayer(hand_key, config, db, work)
            importers.append(importer)
            for size_label, (width, height) in SIZES.items():
                for tags in (0, 3):
                    for inspector in ("open", "collapsed"):
                        repo.mark(hand_id)
                        repo.set_tags(hand_id, TAGS[:tags])
                        if tags:
                            repo.set_note(hand_id, "note present")
                        replayer.review_pane.set_hand(hand_id, "")
                        # The pre-#1170 pane folds a form behind a "Review" toggle; the
                        # icon cluster has nothing to expand, so this is a no-op there.
                        toggle = getattr(replayer.review_pane, "toggle", None)
                        if toggle is not None and os.environ.get("QA977_EXPAND") == "1":
                            toggle.setChecked(True)
                        replayer.resize(width, height)
                        replayer.inspector.set_collapsed(inspector == "collapsed")
                        if hasattr(replayer, "dynamic_hud_box"):
                            replayer.dynamic_hud_box.setChecked(os.environ.get("QA977_HUD") == "1")
                        app.processEvents()
                        app.processEvents()
                        suffix = "-formopen" if os.environ.get("QA977_EXPAND") == "1" else ""
                        if os.environ.get("QA977_HUD") == "1":
                            suffix += "-hud"
                        name = f"{hand_key}-{size_label}-tags{tags}-{inspector}{suffix}"
                        record = measure(replayer, hand_id)
                        record.update(
                            {
                                "case": name,
                                "hand": hand_key,
                                "size": size_label,
                                "tags": tags,
                                "inspector": inspector,
                                "theme": theme,
                                "locale": locale,
                                "scale": scale,
                            }
                        )
                        image = replayer.grab()
                        image.save(str(out / f"{name}.png"))
                        record["png"] = f"{name}.png"
                        record["png_size"] = [image.width(), image.height()]
                        pane = record["pane"]
                        ratio = record["dpr"]
                        crop = image.copy(
                            int(pane["x"] * ratio) - 4,
                            int(pane["y"] * ratio) - 4,
                            int((pane["w"] + 8) * ratio),
                            int((pane["h"] + 8) * ratio),
                        )
                        crop.save(str(out / f"{name}--controls.png"))
                        record["controls_png"] = f"{name}--controls.png"
                        records.append(record)
                        print(
                            f"  {name}: canvas={record['canvas']} pane={pane['w']}x{pane['h']}"
                            f" same_row={record['same_row_as_streets']} overflow={record['overflow_px']}"
                            f" sizes={record['control_sizes']}"
                        )
            replayer.close()
        db.disconnect()

    manifest = out / "manifest.json"
    previous = json.loads(manifest.read_text()) if manifest.exists() else []
    manifest.write_text(json.dumps(previous + records, indent=1))
    print(f"{len(records)} new record(s), {len(previous) + len(records)} total -> {manifest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
