"""Opt-in, privacy-safe diagnostics for Qt visual test campaigns (#1412)."""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
import math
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
_SAFE_TEST_IDS: dict[str, str] = {}
_DETAILS: dict[str, list[dict[str, Any]]] = defaultdict(list)
_SAFE_TEXT = re.compile(r"^[A-Za-z0-9_./#%:+\[\]-]{1,120}$")
_PATH = re.compile(r"(?:[A-Za-z]:[\\/]|/(?:Users|home|private|tmp)/)[^\s,'\"]+")
_SAFE_SYSTEM_TEXT = re.compile(r"^[A-Za-z0-9_.() -]{1,120}$")
_SAFE_ENUMS = {
    "compact",
    "standard",
    "comfortable",
    "dark_teal",
    "light_teal",
    "light_blue",
}
_SAFE_THEME_FILES = {
    "dark_teal.xml": "dark_teal",
    "light_teal.xml": "light_teal",
    "light_blue.xml": "light_blue",
}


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
    nodeid = report.nodeid
    if nodeid in _SAFE_TEST_IDS:
        return
    base, has_parameters = _test_base(nodeid)
    if has_parameters:
        prior_cases = sum(1 for safe_id in _SAFE_TEST_IDS.values() if safe_id.startswith(f"{base}[case-"))
        safe_id = f"{base}[case-{prior_cases + 1}]"
    else:
        safe_id = base
    _SAFE_TEST_IDS[nodeid] = safe_id
    _TEST_ORDER.append(nodeid)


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
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else "<non-finite>"
    if isinstance(value, str):
        if value in _SAFE_THEME_FILES:
            return _SAFE_THEME_FILES[value]
        return value if re.fullmatch(r"#[0-9a-fA-F]{6}", value) or value in _SAFE_ENUMS else "<redacted>"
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
    if nodeid in _SAFE_TEST_IDS:
        return _SAFE_TEST_IDS[nodeid]
    base, has_parameters = _test_base(nodeid)
    return f"{base}[case-1]" if has_parameters else base


def _test_base(nodeid: str) -> tuple[str, bool]:
    # Drop everything after the first parameter delimiter. Parameter values can
    # contain closing brackets, so replacing a bracket pair can leak the suffix.
    has_parameters = "[" in nodeid
    base = nodeid.split("[", 1)[0]
    return _safe_text(_PATH.sub("private-path", base)), has_parameters


def _failure_info(report) -> dict[str, Any]:
    crash = getattr(report.longrepr, "reprcrash", None)
    path = Path(str(getattr(crash, "path", "unknown"))).name if crash is not None else "unknown"
    line = getattr(crash, "lineno", None)
    message = str(getattr(crash, "message", ""))
    exception = message.split(":", 1)[0].split(" ", 1)[0] or "Failure"
    phase = getattr(report, "when", "collection")
    nodeid = getattr(report, "nodeid", "unknown")
    details = _DETAILS.get(nodeid, [])
    detail_signature = hashlib.sha256(
        json.dumps(details, sort_keys=True, separators=(",", ":")).encode("utf-8"),
    ).hexdigest()[:12]
    signature = f"{phase}:{_safe_text(exception)}:{_safe_text(path)}:{line}:{detail_signature}"
    return {
        "test_id": _test_id(nodeid),
        "phase": phase,
        "exception": _safe_text(exception),
        "location": {"file": _safe_text(path), "line": line},
        "signature": signature,
        "details": details,
    }


def _safe_invocation(args: Any) -> list[str]:
    safe = []
    allow_next_marker = False
    for arg in args:
        if not isinstance(arg, str):
            safe.append("<redacted>")
            continue
        if allow_next_marker:
            safe.append(arg if arg == "qt" else "<redacted>")
            allow_next_marker = False
        elif arg == "-m":
            safe.append(arg)
            allow_next_marker = True
        elif arg in {"-q", "-v", "--tb=short", "--disable-warnings"}:
            safe.append(arg)
        elif arg.startswith("tests/") and arg.endswith(".py") and _PATH.search(arg) is None:
            safe.append(arg)
        else:
            safe.append("<redacted>")
    if allow_next_marker:
        safe.append("<redacted>")
    return safe


def build_report(terminalreporter, exitstatus: int, config) -> dict[str, Any]:
    failed_reports = terminalreporter.stats.get("failed", [])
    error_reports = terminalreporter.stats.get("error", [])
    records = [_failure_info(report) for report in (*failed_reports, *error_reports)]
    groups: dict[str, list[str]] = defaultdict(list)
    for record in records:
        groups[record["signature"]].append(record["test_id"])
    tests = list(_TEST_ORDER)
    modules = []
    for arg in getattr(config.invocation_params, "args", ()):
        if isinstance(arg, str) and arg.startswith("tests/") and "::" not in arg:
            modules.append(Path(arg).as_posix())
    return {
        "schema": "fpdb.qt-visual-diagnostics.v1",
        "exit_status": int(exitstatus),
        "environment": environment_summary(),
        "invocation": {
            "command": "python -m pytest",
            "pytest_arguments": _safe_invocation(getattr(config.invocation_params, "args", ())),
            "test_modules": modules,
            "execution_order": "first pytest phase report order",
        },
        "counts": {
            "passed": len(terminalreporter.stats.get("passed", [])),
            "failed": len(failed_reports),
            "errors": len(error_reports),
            "unique_affected_tests": len(
                {getattr(report, "nodeid", "unknown") for report in (*failed_reports, *error_reports)}
            ),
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
