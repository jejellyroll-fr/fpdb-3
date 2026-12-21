"""Opt-in, privacy-safe diagnostics for Qt visual test campaigns (#1412)."""

from __future__ import annotations

import importlib.metadata
import json
import os
import platform
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

from PySide6.QtCore import qVersion
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QApplication, QProxyStyle

_CURRENT_TEST: str | None = None
_TEST_ORDER: list[str] = []
_DETAILS: dict[str, list[dict[str, Any]]] = defaultdict(list)
_SAFE_TEXT = re.compile(r"^[A-Za-z0-9_./#%:+\[\]-]{1,120}$")
_PATH = re.compile(r"(?:[A-Za-z]:[\\/]|/(?:Users|home|private|tmp)/)[^\s,'\"]+")
_SAFE_SYSTEM_TEXT = re.compile(r"^[A-Za-z0-9_.() -]{1,120}$")
_SAFE_ENUMS = {"compact", "standard", "comfortable", "dark_teal", "light_teal", "light_blue"}


def begin_test(nodeid: str) -> None:
    global _CURRENT_TEST
    _CURRENT_TEST = nodeid


def end_test() -> None:
    global _CURRENT_TEST
    _CURRENT_TEST = None


def record_visual_detail(kind: str, widget_id: str, expected: Any, actual: Any) -> None:
    """Record only explicit scalar geometry or colour values supplied by a test."""
    if _CURRENT_TEST is None:
        return
    _DETAILS[_CURRENT_TEST].append(
        {
            "kind": _safe_text(kind),
            "widget_id": _safe_text(widget_id),
            "expected": _safe_value(expected),
            "actual": _safe_value(actual),
        },
    )


def log_report(report) -> None:
    if report.when == "call" and report.nodeid not in _TEST_ORDER:
        _TEST_ORDER.append(report.nodeid)


def _safe_text(value: Any) -> str:
    text = str(value)
    if _SAFE_TEXT.fullmatch(text) and _PATH.search(text) is None:
        return text
    return "<redacted>"


def _safe_system_text(value: Any) -> str:
    text = str(value)
    if _SAFE_SYSTEM_TEXT.fullmatch(text) and _PATH.search(text) is None:
        return text
    return "<redacted>"


def _safe_value(value: Any) -> Any:
    if isinstance(value, bool) or value is None or isinstance(value, int):
        return value
    if isinstance(value, float):
        return value if value == value and abs(value) != float("inf") else "<non-finite>"
    if isinstance(value, str):
        if re.fullmatch(r"#[0-9a-fA-F]{6}", value) or value in _SAFE_ENUMS:
            return value
        return "<redacted>"
    if isinstance(value, dict):
        return {str(key): _safe_value(item) for key, item in value.items() if _SAFE_TEXT.fullmatch(str(key))}
    if isinstance(value, (tuple, list)):
        return [_safe_value(item) for item in value]
    return "<redacted>"


def _package_version(name: str) -> str | None:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def _revision() -> str | None:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
            timeout=2,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.strip()


def _app_summary() -> dict[str, Any]:
    app = QApplication.instance()
    if app is None:
        return {"available": False}
    style_name = base_style_name = None
    font = None
    palette = {}
    screen = None
    try:
        style = app.style()
        style_name = _safe_text(style.objectName())
        if isinstance(style, QProxyStyle):
            base = style.baseStyle()
            base_style_name = _safe_text(base.objectName()) if base is not None else None
    except RuntimeError:
        style_name = "<invalid-style-wrapper>"
    try:
        active_font = app.font()
        font = {
            "family": _safe_system_text(active_font.family()),
            "point_size": active_font.pointSizeF(),
            "pixel_size": active_font.pixelSize(),
            "weight": int(active_font.weight()),
            "italic": active_font.italic(),
        }
        active_palette = app.palette()
        for role in (QPalette.ColorRole.Window, QPalette.ColorRole.Base, QPalette.ColorRole.WindowText, QPalette.ColorRole.Text):
            palette[role.name] = active_palette.color(role).name()
    except RuntimeError:
        font = palette = {"error": "invalid Qt wrapper"}
    try:
        active_screen = app.primaryScreen()
        if active_screen is not None:
            geometry = active_screen.geometry()
            available = active_screen.availableGeometry()
            screen = {
                "geometry": [geometry.x(), geometry.y(), geometry.width(), geometry.height()],
                "available_geometry": [available.x(), available.y(), available.width(), available.height()],
                "device_pixel_ratio": active_screen.devicePixelRatio(),
                "logical_dpi": [active_screen.logicalDotsPerInchX(), active_screen.logicalDotsPerInchY()],
            }
    except RuntimeError:
        screen = {"error": "invalid Qt wrapper"}
    properties = {}
    for name in ("fpdb_qt_material_theme", "fpdb_filter_density"):
        value = app.property(name)
        if value is not None:
            properties[name] = _safe_value(value)
    return {
        "available": True,
        "style": style_name,
        "proxy_base_style": base_style_name,
        "font": font,
        "palette_roles": palette,
        "properties": properties,
        "screen": screen,
        "application_device_pixel_ratio": app.devicePixelRatio(),
    }


def environment_summary() -> dict[str, Any]:
    scale_values = {}
    for name in ("QT_SCALE_FACTOR", "QT_FONT_DPI", "QT_AUTO_SCREEN_SCALE_FACTOR", "QT_ENABLE_HIGHDPI_SCALING"):
        value = os.environ.get(name)
        if value is not None and re.fullmatch(r"[0-9.]{1,12}", value):
            scale_values[name] = value
    return {
        "revision": _revision(),
        "python": sys.version.split()[0],
        "platform": _safe_system_text(platform.platform()),
        "qt_version": qVersion(),
        "packages": {
            name: _package_version(name)
            for name in ("PySide6", "shiboken6", "qt-material", "pypoker-eval")
        },
        "qpa_backend": _safe_text(os.environ.get("QT_QPA_PLATFORM", "default")),
        "scale_environment": scale_values,
        "application": _app_summary(),
    }


def _test_id(nodeid: str) -> str:
    # Parametrized test IDs can contain input data, so keep the test location and
    # hide the parameter payload.
    safe_id = _PATH.sub("<path>", nodeid)
    safe_id = re.sub(r"\[[^]]*\]", "[...]", safe_id)
    return _safe_text(safe_id)


def _failure_info(report) -> dict[str, Any]:
    crash = getattr(report.longrepr, "reprcrash", None)
    path = Path(str(getattr(crash, "path", "unknown"))).name if crash is not None else "unknown"
    line = getattr(crash, "lineno", None)
    message = str(getattr(crash, "message", ""))
    exception = message.split(":", 1)[0].split(" ", 1)[0] or "Failure"
    phase = getattr(report, "when", "collection")
    signature = f"{phase}:{_safe_text(exception)}:{_safe_text(path)}"
    return {
        "test_id": _test_id(getattr(report, "nodeid", "unknown")),
        "phase": phase,
        "exception": _safe_text(exception),
        "location": {"file": _safe_text(path), "line": line},
        "signature": signature,
        "details": _DETAILS.get(getattr(report, "nodeid", ""), []),
    }


def build_report(terminalreporter, exitstatus: int, config) -> dict[str, Any]:
    failed_reports = terminalreporter.stats.get("failed", [])
    error_reports = terminalreporter.stats.get("error", [])
    records = [_failure_info(report) for report in (*failed_reports, *error_reports)]
    groups: dict[str, list[str]] = defaultdict(list)
    for record in records:
        groups[record["signature"]].append(record["test_id"])
    tests = [nodeid for nodeid in _TEST_ORDER]
    modules = []
    for arg in getattr(config.invocation_params, "args", ()):
        if isinstance(arg, str) and arg.startswith("tests/") and "::" not in arg:
            modules.append(Path(arg).as_posix())
    return {
        "schema": "fpdb.qt-visual-diagnostics.v1",
        "exit_status": int(exitstatus),
        "environment": environment_summary(),
        "invocation": {"test_modules": modules, "execution_order": "argument order"},
        "counts": {
            "passed": len(terminalreporter.stats.get("passed", [])),
            "failed": len(failed_reports),
            "errors": len(error_reports),
            "unique_affected_tests": len({record["test_id"] for record in records}),
        },
        "test_order": [_test_id(nodeid) for nodeid in tests],
        "failures": records,
        "failure_groups": [
            {"signature": signature, "count": len(test_ids), "test_ids": sorted(test_ids)}
            for signature, test_ids in sorted(groups.items())
        ],
    }


def write_report(path: str | Path, report: dict[str, Any]) -> Path:
    destination = Path(path).expanduser()
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return destination
