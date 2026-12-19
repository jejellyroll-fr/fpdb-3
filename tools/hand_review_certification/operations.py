"""Operation recording and revision-adaptive viewer controls (#976)."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import tempfile
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from time import perf_counter
from typing import Any

from PySide6.QtCore import qVersion
from PySide6.QtWidgets import QApplication

from tools.hand_review_certification.fixture import clone_file, revision
from tools.hand_review_certification.harness import (
    close_viewer,
    create_viewer,
    make_config,
    no_dialogs,
    no_empty_state,
    open_database,
)
from tools.hand_review_certification.recorder import QueryRecorder, Statement, attach

FILTER_SPECS = (
    {"name": "all", "state": "all", "tags": (), "mode": "any"},
    {"name": "favorites", "state": "favorites", "tags": (), "mode": "any"},
    {"name": "to_review", "state": "to_review", "tags": (), "mode": "any"},
    {"name": "reviewed", "state": "reviewed", "tags": (), "mode": "any"},
    {"name": "tag_any", "state": "all", "tags": (1, 2), "mode": "any"},
    {"name": "tag_all", "state": "all", "tags": (1, 2), "mode": "all"},
    {"name": "combined", "state": "to_review", "tags": (1, 2), "mode": "all"},
)
PRIVATE_MARKERS = ("private synthetic note", "unicode-√", "\ufeffBOM tag", "é tude", "thin value")
RENDERED_WORKLOADS = frozenset({"cash_full_load", "cash_cached_page", "tournament_capped_reload"})
RENDERED_PREFIXES = ("column_", "export_", "edit_")


def expects_rendered(workload: str) -> bool:
    """Whether this workload must prove a nonempty, completely rendered page."""
    return workload in RENDERED_WORKLOADS or workload.startswith(RENDERED_PREFIXES)


def rendered_hand_ids(viewer: Any) -> list[int]:
    """Read the IDs actually present in the displayed model, in display order."""
    model = getattr(viewer, "filterModel", None) or viewer.model
    column = viewer.colnum["HandId"]
    ids: list[int] = []
    for row in range(model.rowCount()):
        value = model.index(row, column).data()
        if value is not None:
            ids.append(int(value))
    return ids


@dataclass
class ViewerSession:
    """One real viewer, its isolated configuration, and its recorder."""

    kind: str
    viewer: Any
    module: Any
    database: Any
    recorder: QueryRecorder
    temporary: tempfile.TemporaryDirectory
    clone_method: str

    def close(self, app: QApplication) -> None:
        close_viewer(self.viewer, self.database, app)
        self.temporary.cleanup()


def ids_digest(ids: list[Any]) -> str:
    return hashlib.sha256(json.dumps([int(hand_id) for hand_id in ids], separators=(",", ":")).encode()).hexdigest()


def set_filter(viewer: Any, spec: dict[str, Any]) -> None:
    """Apply the same logical filter through each revision's own control API."""
    draft = getattr(viewer, "review_filter", None)
    if draft is not None:
        draft.edit_state(spec["state"])
        draft.edit_tags(spec["tags"])
        draft.edit_mode(spec["mode"])
        draft.apply()
        return
    selector = getattr(viewer, "flag_favorites", None)
    if selector is not None:
        choice = {
            "all": "all",
            "favorites": "marked",
            "to_review": "unreviewed",
            "reviewed": "reviewed",
        }[spec["state"]]
        selector.blockSignals(True)
        selector.setCurrentIndex(selector.findData(choice))
        selector.blockSignals(False)
    if hasattr(viewer, "_filter_tag_ids"):
        viewer._filter_tag_ids = set(spec["tags"])  # pylint: disable=protected-access
        viewer._filter_tag_mode = spec["mode"]  # pylint: disable=protected-access


def metadata_call(session: ViewerSession, hand_ids: list[int]) -> bool:
    """Read one page's metadata through the revision's own bounded entry point."""
    viewer = session.viewer
    if session.kind == "tournament":
        column = getattr(viewer, "annotation_column", None)
        if column is None:
            return False
        column.load(hand_ids)
        return True
    if hasattr(viewer, "_load_annotations"):
        viewer._load_annotations(hand_ids)  # pylint: disable=protected-access
        return True
    if hasattr(viewer, "_load_bookmarks"):
        viewer._load_bookmarks(hand_ids)  # pylint: disable=protected-access
        return True
    return False


def refresh_edit(session: ViewerSession, hand_id: int) -> None:
    """Refresh a row after a repository edit, using the revision's own path."""
    viewer = session.viewer
    if hasattr(viewer, "refresh_annotations"):
        viewer.refresh_annotations([hand_id])
    elif hasattr(viewer, "_on_annotations_changed"):
        viewer._on_annotations_changed(hand_id)  # pylint: disable=protected-access
    else:
        metadata_call(session, [hand_id])


def _wrap(owner: Any, name: str, recorder: QueryRecorder, phase: str) -> None:
    original = getattr(owner, name, None)
    if original is None:
        return

    def wrapped(*args: Any, **kwargs: Any) -> Any:
        with recorder.scope(phase):
            return original(*args, **kwargs)

    setattr(owner, name, wrapped)


def _install_phases(session: ViewerSession) -> None:
    viewer = session.viewer
    recorder = session.recorder
    _wrap(viewer, "get_hand_ids_from_date_range", recorder, "population")
    _wrap(viewer, "importhand", recorder, "hand_build")
    _wrap(viewer, "addHandRow", recorder, "rows")
    _wrap(viewer, "_fit_columns", recorder, "layout")
    if session.kind == "tournament":
        column = getattr(viewer, "annotation_column", None)
        if column is not None:
            _wrap(column, "load", recorder, "metadata")
    elif hasattr(viewer, "_load_annotations"):
        _wrap(viewer, "_load_annotations", recorder, "metadata")
        _wrap(viewer, "refresh_annotations", recorder, "metadata")
        _wrap(viewer, "_reload_page_annotations", recorder, "metadata")
    else:
        _wrap(viewer, "_load_bookmarks", recorder, "metadata")


def query_groups(statements: list[Statement]) -> list[dict[str, Any]]:
    """Aggregate repeated calls without losing per-operation raw evidence."""
    grouped: dict[tuple[str, str], dict[str, Any]] = {}
    for statement in statements:
        key = (statement.phase, statement.label)
        group = grouped.setdefault(
            key,
            {
                "phase": statement.phase,
                "label": statement.label,
                "statements": 0,
                "rows": 0,
                "execute_ms": 0.0,
                "fetch_ms": 0.0,
                "errors": 0,
                "sql_sample": statement.sql,
            },
        )
        group["statements"] += 1
        group["rows"] += statement.rows
        group["execute_ms"] += statement.execute_ms
        group["fetch_ms"] += statement.fetch_ms
        group["errors"] += int(bool(statement.error))
    return sorted(grouped.values(), key=lambda group: (group["phase"], group["label"]))


class Runner:  # pylint: disable=too-many-instance-attributes  # revision, fixture, Qt and raw results
    """Create isolated real-viewer sessions and append raw operation results."""

    def __init__(self, repo: Path, fixture: Path, out_dir: Path, label: str, repeats: int) -> None:  # pylint: disable=too-many-arguments
        self.repo = repo
        self.fixture = fixture
        self.out_dir = out_dir
        self.label = label
        self.repeats = repeats
        self.suite = "unknown"
        self.page_sizes: list[int] = []
        self.revision = revision(repo)
        self.app = QApplication.instance() or QApplication([])
        self.results: list[dict[str, Any]] = []
        self.notes: list[str] = []
        self.work_root = out_dir / "work"
        self.work_root.mkdir(parents=True, exist_ok=True)

    def session(self, kind: str, page_size: int = 100) -> ViewerSession:
        temporary = tempfile.TemporaryDirectory(  # pylint: disable=consider-using-with  # ViewerSession owns cleanup
            prefix=f"{self.label}-{kind}-", dir=self.work_root
        )
        session_fixture = Path(temporary.name) / "fixture.sqlite3"
        clone_method = clone_file(self.fixture, session_fixture)
        config = make_config(self.repo, session_fixture, Path(temporary.name) / "config")
        database = open_database(config)
        recorder = attach(database)
        viewer, module = create_viewer(kind, config, database, page_size)
        session = ViewerSession(kind, viewer, module, database, recorder, temporary, clone_method)
        _install_phases(session)
        return session

    def record(
        self,
        session: ViewerSession,
        workload: str,
        operation: Callable[[], Any],
        *,
        repeat: int,
        spec: dict[str, Any],
        connection: str,
        cache: str,
        page_size: int,
        page: Any,
    ) -> dict[str, Any]:  # pylint: disable=too-many-arguments,too-many-locals  # one complete raw sample
        """Run one operation and retain its raw queries, scopes, and sample timings."""
        viewer = session.viewer
        recorder = session.recorder
        recorder.reset()
        with no_dialogs(session.module), no_empty_state(session.module), recorder.scope("operation"):
            started = perf_counter()
            value = operation()
            operation_ms = (perf_counter() - started) * 1000
            with recorder.scope("paint"):
                paint_started = perf_counter()
                viewer.view.repaint()
                self.app.processEvents()
                paint_ms = (perf_counter() - paint_started) * 1000
            wall_ms = (perf_counter() - started) * 1000
        ids = value.get("ids", []) if isinstance(value, dict) else []
        exported = value.get("text", "") if isinstance(value, dict) else ""
        page_ids = [int(hand_id) for hand_id in value.get("page_ids", [])] if isinstance(value, dict) else []
        render_expected = expects_rendered(workload)
        rendered_ids = rendered_hand_ids(viewer) if render_expected else []
        render_ok = value.get("render_ok", True) if isinstance(value, dict) else False
        request_status = str(getattr(viewer.filters, "certification_request_status", ""))
        rendered_match = None
        if render_expected:
            rendered_match = (
                bool(page_ids)
                and render_ok is True
                and len(rendered_ids) == len(page_ids)
                and set(rendered_ids) == set(page_ids)
                and (workload != "cash_full_load" or request_status == "displayed")
            )
        result = {
            "revision": self.revision,
            "label": self.label,
            "fixture_clone": session.clone_method,
            "workload": workload,
            "viewer": session.kind,
            "filter": spec["name"],
            "filter_state": spec["state"],
            "filter_tags": list(spec["tags"]),
            "filter_mode": spec["mode"],
            "connection": connection,
            "cache": cache,
            "page_size": page_size,
            "page": page,
            "repeat": repeat,
            "operation_ms": operation_ms,
            "paint_ms": paint_ms,
            "wall_ms": wall_ms,
            "model_rows": viewer.model.rowCount(),
            "rendered_ids_match": rendered_match,
            "rendered_row_count": len(rendered_ids) if render_expected else None,
            "expected_row_count": len(page_ids) if render_expected else None,
            "rendered_ids_sha256": ids_digest(sorted(rendered_ids)) if render_expected else "",
            "expected_page_ids_sha256": ids_digest(sorted(page_ids)) if render_expected else "",
            "render_ok": render_ok if render_expected else None,
            "filter_request_status": request_status,
            "population_count": len(ids),
            "ids_sha256": ids_digest(ids) if ids else "",
            "private_leaks": [marker for marker in PRIVATE_MARKERS if marker in exported],
            "value": self._value_summary(session, value),
            "queries": query_groups(recorder.statements),
            "scopes": [asdict(scope) for scope in recorder.scopes],
            "statement_count": len(recorder.statements),
            "rows_fetched": recorder.rows,
            "execute_ms": sum(statement.execute_ms for statement in recorder.statements),
            "fetch_ms": sum(statement.fetch_ms for statement in recorder.statements),
        }
        self.results.append(result)
        return result

    @staticmethod
    def _value_summary(session: ViewerSession, value: Any) -> dict[str, Any]:
        if not isinstance(value, dict):
            return {"type": type(value).__name__}
        summary = {key: item for key, item in value.items() if key not in {"ids", "text", "page_ids"}}
        ids = value.get("ids", [])
        if ids:
            summary.update({"first_id": ids[0], "last_id": ids[-1], "page_ids": len(value.get("page_ids", []))})
        if "text" in value:
            summary["text_chars"] = len(value["text"])
            summary["text_sha256"] = hashlib.sha256(value["text"].encode()).hexdigest()
        column = getattr(session.viewer, "annotation_column", None)
        if column is not None:
            summary["annotations_held"] = len(column.annotations)
        return summary

    def manifest(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "revision": self.revision,
            "repo": str(self.repo),
            "fixture": str(self.fixture),
            "fixture_path": str(self.fixture),
            "repeats": self.repeats,
            "suite": self.suite,
            "page_sizes": self.page_sizes,
            "python": platform.python_version(),
            "platform": platform.platform(),
            "qt": qVersion(),
            "environment": {
                "PYTHONPATH": os.environ.get("PYTHONPATH", ""),
                "QT_LOGGING_RULES": os.environ.get("QT_LOGGING_RULES", ""),
                "QT_QPA_PLATFORM": os.environ.get("QT_QPA_PLATFORM", ""),
            },
            "fixture_clone_methods": sorted({result["fixture_clone"] for result in self.results}),
            "results": len(self.results),
        }
