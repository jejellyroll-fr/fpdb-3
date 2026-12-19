"""Supplemental real-viewer captures; this is NOT the fpdb-visual-qa skill audit.

The real viewers, sidebar and QA main-window stub are used. The supplemental part
is an explicit annotated-subset reload plus measurements; this is not a skill audit.
Viewer construction, hand building, annotations, selection, keyboard, export and
painting are real.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

REPO = Path(os.environ.get("FPDB_VISUAL_REPO", "/tmp/wt976c"))
DEMO = Path("/tmp/fpdb976-visual/demo")
DEMO_DB = DEMO / "demo.db3"
QA_SCRIPTS = REPO / ".agents/skills/fpdb-visual-qa/scripts"
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tools"))
sys.path.insert(0, str(QA_SCRIPTS))

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QAbstractScrollArea, QApplication  # noqa: E402

from fpdb_3_legacy import SQL, GuiHandViewer, GuiTourHandViewer  # noqa: E402
from fpdb_3_legacy.ThemeManager import ThemeManager  # noqa: E402
from fpdb_3_legacy.table_export import table_text  # noqa: E402
from tools.hand_review_certification.harness import close_viewer, make_config, no_dialogs, no_empty_state  # noqa: E402
from tools.hand_review_certification.fixture import clone_file  # noqa: E402
from ui_audit import Pixels, check, install_language  # noqa: E402
import capture_wiki_screenshots as wiki  # noqa: E402

PRIVATE_MARKERS = ("private synthetic visual note", "unicode-√", "\ufeffBOM tag", "é tude", "thin value")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("offscreen", "simulated-dpr2", "native"), required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--viewers", default="cash,tournament")
    parser.add_argument("--themes", default="dark_teal.xml,light_blue.xml")
    parser.add_argument("--languages", default="en,fr_FR,pseudo")
    parser.add_argument("--sizes", default="1400x820,1024x640")
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--allow-legacy", action="store_true", help="control run without an Annotations column")
    return parser.parse_args()


def screen_record(app: QApplication) -> list[dict[str, Any]]:
    return [
        {
            "name": screen.name(),
            "geometry": [screen.geometry().x(), screen.geometry().y(), screen.geometry().width(), screen.geometry().height()],
            "device_pixel_ratio": screen.devicePixelRatio(),
            "logical_dpi": [screen.logicalDotsPerInchX(), screen.logicalDotsPerInchY()],
            "physical_dpi": [screen.physicalDotsPerInchX(), screen.physicalDotsPerInchY()],
        }
        for screen in app.screens()
    ]


def annotated_ids(database: Any, kind: str, population: list[int]) -> list[int]:
    predicate = "h.tourneyId IS NULL" if kind == "cash" else "h.tourneyId IS NOT NULL"
    cursor = database.get_cursor()
    cursor.execute(
        f"""SELECT h.id, h.startTime, COUNT(bt.tagId) AS tag_count
            FROM Hands h JOIN HandBookmarks b ON b.handId = h.id
            LEFT JOIN HandBookmarkTags bt ON bt.bookmarkId = b.id
            WHERE {predicate}
            GROUP BY h.id, h.startTime
            ORDER BY h.startTime, h.id"""
    )
    annotated = [(int(row[0]), str(row[1]), int(row[2])) for row in cursor.fetchall()]
    population_set = set(population)
    in_population = [row for row in annotated if row[0] in population_set]
    if not in_population:
        raise RuntimeError("the filtered population has no annotated hands")
    ids = population[:12]
    overflow = max(in_population, key=lambda row: (row[2], row[0]))
    if overflow[0] not in ids:
        ids.append(overflow[0])
    bookmarked = {row[0] for row in annotated}
    plain = next((hand_id for hand_id in population if hand_id not in bookmarked), None)
    if plain is not None:
        ids.append(plain)
    return ids


def selected_ids(viewer: Any) -> list[int]:
    if hasattr(viewer, "selected_hand_ids"):
        return [int(value) for value in viewer.selected_hand_ids()]
    column = viewer.colnum["HandId"]
    return [int(index.data()) for index in viewer.view.selectionModel().selectedRows(column)]


def annotation_evidence(viewer: Any) -> dict[str, Any]:
    column = getattr(viewer, "annotation_column", None)
    if column is None:
        return {"status": "NOT AVAILABLE ON THIS REVISION", "all_tag_names_in_accessible_text": True}
    hand_id, annotations = max(
        column.annotations.items(),
        key=lambda pair: (len(pair[1].tag_names), -pair[0]),
        default=(0, None),
    )
    if annotations is None:
        return {"status": "NOT VERIFIED", "error": "no annotations held"}
    row = column.row_of(hand_id)
    item = viewer.model.item(row, viewer.colnum["Annotations"]) if row is not None else None
    words = item.data(Qt.ItemDataRole.AccessibleTextRole) if item is not None else ""
    tooltip = item.toolTip() if item is not None else ""
    pixmap = item.data(Qt.ItemDataRole.DecorationRole) if item is not None else None
    names = list(annotations.tag_names)
    return {
        "hand_id": hand_id,
        "row": row,
        "tag_count": len(names),
        "tag_names": names,
        "accessible_text": words,
        "tooltip": tooltip,
        "all_tag_names_in_accessible_text": all(name in (words or "") for name in names),
        "note_text_in_accessible_text": "private synthetic visual note" in (words or ""),
        "pixmap": None if pixmap is None else {
            "width": pixmap.width(),
            "height": pixmap.height(),
            "device_pixel_ratio": pixmap.devicePixelRatio(),
        },
    }


def row_crop(viewer: Any, image: Any, row: int, path: Path) -> dict[str, Any]:
    view = viewer.view
    index = view.model().index(row, 0)
    cell_rect = view.visualRect(index)
    from PySide6.QtCore import QRect

    rect = QRect(0, cell_rect.top(), view.viewport().width(), cell_rect.height())
    ratio = image.devicePixelRatio()
    origin = view.viewport().mapTo(viewer, QPoint(0, 0))
    box = [
        round((rect.left() + origin.x()) * ratio),
        round((rect.top() + origin.y()) * ratio),
        round((rect.right() + origin.x() + 1) * ratio),
        round((rect.bottom() + origin.y() + 1) * ratio),
    ]
    image.copy(QRect(*box)).save(str(path))
    pixels = Pixels(image)
    # Contrast is measured on the Date cell, not on card images elsewhere in the row.
    # Slice the grab directly: visibleRegion() is empty under the hidden QA parent.
    cell_box = [
        round((cell_rect.left() + origin.x()) * ratio),
        round((cell_rect.top() + origin.y()) * ratio),
        round((cell_rect.right() + origin.x() + 1) * ratio),
        round((cell_rect.bottom() + origin.y() + 1) * ratio),
    ]
    left, top, right, bottom = cell_box
    height, width = pixels.rgb.shape[:2]
    left, top, right, bottom = max(left, 0), max(top, 0), min(right, width), min(bottom, height)
    region = pixels.rgb[top:bottom, left:right] if right - left >= 2 and bottom - top >= 2 else None
    contrast = pixels.contrast(region) if region is not None else None
    return {
        "row": row,
        "logical_rect": [rect.x(), rect.y(), rect.width(), rect.height()],
        "contrast_logical_rect": [cell_rect.x(), cell_rect.y(), cell_rect.width(), cell_rect.height()],
        "image_box": box,
        "contrast_image_box": cell_box,
        "crop": path.name,
        "contrast": None if contrast is None else {
            "ratio": contrast[0],
            "text_rgb": contrast[1],
            "background_rgb": contrast[2],
            "wcag_aa_normal_text": contrast[0] >= 4.5,
        },
    }


def annotation_column_geometry(viewer: Any) -> dict[str, Any]:
    if not hasattr(viewer, "annotation_column") or "Annotations" not in viewer.colnum:
        return {"status": "NOT AVAILABLE ON THIS REVISION"}
    view = viewer.view
    column = viewer.colnum["Annotations"]
    position = view.columnViewportPosition(column)
    width = view.columnWidth(column)
    scroll = view.horizontalScrollBar()
    return {
        "column": column,
        "hidden": view.isColumnHidden(column),
        "viewport_position": position,
        "width": width,
        "viewport_width": view.viewport().width(),
        "intersects_viewport": position < view.viewport().width() and position + width > 0,
        "horizontal_scroll": [scroll.value(), scroll.minimum(), scroll.maximum()],
    }


def scroll_container(widget: Any, viewer: Any) -> Any:
    node = widget.parentWidget()
    while node is not None and node is not viewer:
        if isinstance(node, QAbstractScrollArea):
            return node
        node = node.parentWidget()
    return None


def scroll_record(container: Any) -> dict[str, Any]:
    if container is None:
        return {"status": "NO SCROLL ANCESTOR"}
    bar = container.horizontalScrollBar()
    return {
        "class": type(container).__name__,
        "object_name": container.objectName(),
        "value": bar.value(),
        "minimum": bar.minimum(),
        "maximum": bar.maximum(),
    }


def control_geometry(viewer: Any) -> dict[str, Any]:
    recorded = {}
    for name in ("review_bar", "flag_tags", "row_tags"):
        widget = getattr(viewer, name, None)
        if widget is None:
            continue
        origin = widget.mapTo(viewer, QPoint(0, 0))
        recorded[name] = {
            "class": type(widget).__name__,
            "visible": widget.isVisibleTo(viewer),
            "logical_box": [origin.x(), origin.y(), widget.width(), widget.height()],
            "inside_viewer": viewer.rect().contains(widget.rect().translated(origin)),
            "text": getattr(widget, "text", lambda: "")(),
            "accessible_name": widget.accessibleName(),
            "tooltip": widget.toolTip(),
            "scroll_ancestor": scroll_record(scroll_container(widget, viewer)),
        }
    return recorded


def save_case_image(viewer: Any, path: Path, state: str) -> tuple[Any, list[dict[str, Any]]]:
    app = QApplication.instance()
    for _ in range(4):
        app.processEvents()
    image = viewer.grab()
    app.processEvents()
    image = viewer.grab()
    app.processEvents()
    image.save(str(path))
    findings = check(viewer, image)
    for finding in findings:
        finding["state"] = state
    return image, findings


def run_case(app: QApplication, args: argparse.Namespace, kind: str, theme: str, language: str, size: tuple[int, int], work: Path) -> dict[str, Any]:
    stem = f"{kind}-{theme.removesuffix('.xml')}-{language}-{size[0]}x{size[1]}"
    record: dict[str, Any] = {
        "case": stem,
        "mode": args.mode,
        "viewer": kind,
        "theme": theme,
        "language": language,
        "requested_size": list(size),
        "status": "NOT VERIFIED",
        "images": [],
        "findings": [],
    }
    temporary = tempfile.TemporaryDirectory(prefix="fpdb976-visual-", dir=work)
    root = Path(temporary.name)
    try:
        os.environ["FPDB_DATA_DIR"] = str(root / "data")
        cloned = root / "fixture.sqlite3"
        record["fixture_clone"] = clone_file(DEMO_DB, cloned)
        config = make_config(DEMO, cloned, root / "config")
        install_language(language, config)
        if not ThemeManager().set_qt_material_theme(theme, save=False, apply_to_ui=True):
            raise RuntimeError(f"unknown theme {theme}")
        sql = SQL.Sql(db_server=config.get_db_parameters()["db-server"])
        window = wiki.make_stub_window(config, sql)
        if kind == "cash":
            viewer = GuiHandViewer.GuiHandViewer(config, sql, window)
        else:
            viewer = GuiTourHandViewer.TourHandViewer(config, sql, window)
        module = sys.modules[type(viewer).__module__]
        database = viewer.db
        record["platform"] = app.platformName()
        record["application_device_pixel_ratio"] = app.devicePixelRatio()
        record["viewer_device_pixel_ratio"] = viewer.devicePixelRatioF()
        record["screens"] = screen_record(app)
        population = [int(value) for value in viewer.get_hand_ids_from_date_range(*viewer.filters.getDates())]
        record["population_count"] = len(population)
        record["population_first_ids"] = population[:12]
        ids = annotated_ids(database, kind, population)
        if kind == "cash":
            viewer.page_size = len(ids)
        viewer.resize(*size)
        viewer.show()
        for _ in range(3):
            app.processEvents()
        record["splitter_sizes"] = list(viewer.sizes())
        record["control_geometry"] = control_geometry(viewer)
        with no_dialogs(module), no_empty_state(module):
            record["reload_returned"] = viewer.reload_hands(ids)
            for _ in range(5):
                app.processEvents()
            record["requested_hand_ids"] = ids
            record["displayed_hand_ids"] = [int(value) for value in viewer.displayed_hand_ids()]
            record["model_rows"] = viewer.model.rowCount()
            if viewer.model.rowCount() == 0:
                raise RuntimeError("the real viewer loaded no rows")
            record["row_heights"] = [viewer.view.rowHeight(row) for row in range(viewer.model.rowCount())]
            record["row_hand_heights"] = {
                str(hand_id): viewer.view.rowHeight(row)
                for row, hand_id in enumerate(record["displayed_hand_ids"])
            }
            record["annotations"] = annotation_evidence(viewer)
            record["annotated_displayed_ids"] = sorted(getattr(viewer.annotation_column, "annotations", {})) if hasattr(viewer, "annotation_column") else []
            exported = table_text(viewer.view, whole_table=True, include_headers=True, delimiter=",")
            record["export"] = {
                "characters": len(exported),
                "sha256": hashlib.sha256(exported.encode()).hexdigest(),
                "private_leaks": [marker for marker in PRIVATE_MARKERS if marker in exported],
            }
            image, findings = save_case_image(viewer, args.out / f"{stem}-default.png", "default")
            record["images"].append(f"{stem}-default.png")
            record["findings"].extend(findings)
            record["default_image"] = {
                "logical_size": [viewer.width(), viewer.height()],
                "physical_size": [image.width(), image.height()],
                "image_device_pixel_ratio": image.devicePixelRatio(),
            }
            record["splitter_sizes_loaded"] = list(viewer.sizes())
            record["row_heights_settled"] = [viewer.view.rowHeight(row) for row in range(viewer.model.rowCount())]
            record["row_hand_heights_settled"] = {
                str(hand_id): viewer.view.rowHeight(row)
                for row, hand_id in enumerate(record["displayed_hand_ids"])
            }
            record["control_geometry_loaded"] = control_geometry(viewer)
            record["annotation_column_geometry"] = annotation_column_geometry(viewer)
            if size[0] != 1400 and hasattr(viewer, "row_tags"):
                container = scroll_container(viewer.row_tags, viewer)
                record["review_row_scroll_before"] = scroll_record(container)
                if container is not None:
                    container.horizontalScrollBar().setValue(container.horizontalScrollBar().maximum())
                    for _ in range(3):
                        app.processEvents()
                    scrolled_image, findings = save_case_image(viewer, args.out / f"{stem}-row-tags-scrolled.png", "row tags scrolled")
                    record["images"].append(f"{stem}-row-tags-scrolled.png")
                    record["findings"].extend(findings)
                    record["review_row_scroll_after"] = scroll_record(container)
                    record["row_tags_scrolled_geometry"] = control_geometry(viewer)["row_tags"]
                    record["row_tags_scrolled_status"] = (
                        "REACHED" if record["row_tags_scrolled_geometry"]["inside_viewer"] else "NOT VERIFIED"
                    )
                    record["row_tags_scrolled_image_physical_size"] = [scrolled_image.width(), scrolled_image.height()]
            if size[0] == 1400:
                viewer.view.selectRow(0)
                for _ in range(3):
                    app.processEvents()
                before = selected_ids(viewer)
                selected_image, findings = save_case_image(viewer, args.out / f"{stem}-selected.png", "selected")
                record["images"].append(f"{stem}-selected.png")
                record["findings"].extend(findings)
                record["selection_before_keyboard"] = before
                record["selection_crop"] = row_crop(viewer, selected_image, 0, args.out / f"{stem}-selected-row.png")
                record["images"].append(f"{stem}-selected-row.png")
                viewer.view.setFocus(Qt.FocusReason.TabFocusReason)
                QTest.keyClick(viewer.view, Qt.Key.Key_Down)
                for _ in range(3):
                    app.processEvents()
                after = selected_ids(viewer)
                record["selection_after_keyboard"] = after
                record["keyboard_moved"] = after != before
                keyboard_image, findings = save_case_image(viewer, args.out / f"{stem}-keyboard.png", "keyboard")
                record["images"].append(f"{stem}-keyboard.png")
                record["findings"].extend(findings)
                record["keyboard_image_physical_size"] = [keyboard_image.width(), keyboard_image.height()]
            if kind == "tournament" and hasattr(viewer, "annotation_column"):
                scroll = viewer.view.horizontalScrollBar()
                position = viewer.view.columnViewportPosition(viewer.colnum["Annotations"])
                record["annotations_scroll_request"] = {
                    "before": scroll.value(),
                    "column_viewport_position": position,
                    "target": scroll.value() + position,
                    "maximum": scroll.maximum(),
                }
                scroll.setValue(scroll.value() + position)
                for _ in range(3):
                    app.processEvents()
                scrolled_image, findings = save_case_image(viewer, args.out / f"{stem}-annotations-scrolled.png", "annotations scrolled")
                record["images"].append(f"{stem}-annotations-scrolled.png")
                record["findings"].extend(findings)
                record["annotation_column_geometry_scrolled"] = annotation_column_geometry(viewer)
                record["annotations_scrolled_status"] = (
                    "REACHED" if record["annotation_column_geometry_scrolled"]["intersects_viewport"] else "NOT VERIFIED"
                )
                record["annotations_scrolled_image_physical_size"] = [scrolled_image.width(), scrolled_image.height()]
        replayer = getattr(viewer, "replayer", None)
        if replayer is not None:
            replayer.close()
        viewer.close()
        close_viewer(viewer, database, app)
        window.close()
        window.deleteLater()
        app.processEvents()
        expected_ratio = 2.0 if args.mode in {"simulated-dpr2", "native"} else 1.0
        actual_ratio = float(record["default_image"]["image_device_pixel_ratio"])
        record["requested_image_dpr"] = expected_ratio
        record["actual_image_dpr"] = actual_ratio
        ratio_ok = abs(actual_ratio - expected_ratio) < 0.01
        if args.mode == "native":
            ratio_ok = ratio_ok and app.platformName() == "cocoa" and any(
                screen["device_pixel_ratio"] == 2.0 for screen in record["screens"]
            )
        failures = list(record["findings"])
        if not ratio_ok:
            failures.append({"check": "dpr_not_reached", "detail": f"wanted {expected_ratio}, got {actual_ratio}"})
        if size[0] == 1400 and not record.get("keyboard_moved"):
            failures.append({"check": "keyboard_navigation", "detail": "Down did not change the selected hand"})
        if record["export"]["private_leaks"]:
            failures.append({"check": "private_export", "detail": record["export"]["private_leaks"]})
        contrast = record.get("selection_crop", {}).get("contrast")
        if contrast is not None and not contrast["wcag_aa_normal_text"]:
            failures.append({"check": "selection_contrast", "detail": contrast})
        if record.get("annotations_scrolled_status") == "NOT VERIFIED":
            failures.append({"check": "annotations_scroll", "detail": "scrollTo did not bring Annotations into the viewport"})
        if record.get("row_tags_scrolled_status") == "NOT VERIFIED":
            failures.append({"check": "row_tags_scroll", "detail": "the compact row-tag picker remained outside the viewer"})
        if not args.allow_legacy and not record["annotations"].get("all_tag_names_in_accessible_text"):
            failures.append({"check": "accessible_overflow", "detail": "not every overflow tag is named"})
        record["status"] = "FAIL" if failures else "MEASUREMENTS CLEAN - VISUAL INSPECTION REQUIRED"
        if ratio_ok and not failures:
            record["status"] = "MEASUREMENTS CLEAN - VISUAL INSPECTION REQUIRED"
        if not ratio_ok:
            record["status"] = "NOT VERIFIED"
            record["error"] = f"requested image DPR {expected_ratio} was not reached: {actual_ratio}"
    except Exception as exc:  # noqa: BLE001 - a failed case is evidence, not a reason to skip it
        record["status"] = "NOT VERIFIED"
        record["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        temporary.cleanup()
    return record


def main() -> int:
    args = parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    work = args.out / "work"
    work.mkdir()
    app = QApplication.instance() or QApplication([])
    viewers = args.viewers.split(",")
    themes = args.themes.split(",")
    languages = args.languages.split(",")
    sizes = [tuple(int(value) for value in size.split("x")) for size in args.sizes.split(",")]
    if args.smoke:
        viewers, themes, languages, sizes = viewers[:1], themes[:1], languages[:1], sizes[:1]
    manifest: dict[str, Any] = {
        "harness": "supplemental real-viewer capture; NOT the fpdb-visual-qa skill audit",
        "mode": args.mode,
        "application_repo": str(REPO),
        "allow_legacy": args.allow_legacy,
        "synthetic_database": str(DEMO_DB),
        "sidebar": "real sidebar and QA main-window stub; supplemental annotated-subset reload, not a skill audit",
        "platform": app.platformName(),
        "application_device_pixel_ratio": app.devicePixelRatio(),
        "environment": {key: os.environ.get(key, "") for key in ("QT_QPA_PLATFORM", "QT_SCALE_FACTOR", "QT_FONT_DPI")},
        "screens": screen_record(app),
        "cases": [],
    }
    for kind in viewers:
        for theme in themes:
            for language in languages:
                for size in sizes:
                    record = run_case(app, args, kind, theme, language, size, work)
                    manifest["cases"].append(record)
                    (args.out / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                    print(record["case"], record["status"], flush=True)
    manifest["summary"] = {
        "cases": len(manifest["cases"]),
        "not_verified": sum(case["status"] == "NOT VERIFIED" for case in manifest["cases"]),
        "failed": sum(case["status"] == "FAIL" for case in manifest["cases"]),
        "measurements_clean": sum(case["status"].startswith("MEASUREMENTS CLEAN") for case in manifest["cases"]),
        "findings": sum(len(case["findings"]) for case in manifest["cases"]),
    }
    (args.out / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(manifest["summary"], indent=2))
    return 1 if manifest["summary"]["not_verified"] or manifest["summary"]["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
