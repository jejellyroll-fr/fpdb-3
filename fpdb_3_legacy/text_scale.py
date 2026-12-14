"""The application's text size preference (#946).

Text followed the platform default, and many labels, tables and graph titles
use fixed sizes in their own stylesheets, so a high-resolution screen or a user
who needs larger text had nothing to turn. One factor now scales all of it:

* the application font, from the font Qt started with (kept as a property of
  the application, so a second call never scales an already scaled font);
* the theme stylesheet -- qt_material's ``font-size: 13px`` and fpdb's polish --
  which ``ThemeManager`` scales from its unscaled text each time it applies it;
* the ``font-size`` of every widget's own stylesheet, and of a label's rich
  text, through one event filter: the text the code set is kept beside the
  scaled one, so switching theme or size again rescales from it, never from an
  already scaled value;
* graph titles and axis labels, drawn by pyqtgraph rather than by widgets:
  :func:`scale_plot`, called when a graph is drawn and again on every size
  change, so a graph already on screen follows too.

HUD overlays keep their own size (#764): they run in the HUD process, which never
applies this factor, and the HUD previews inside the preferences dialog opt out
with :func:`keep_text_size`.

After thecrawler1's fork, which enlarged all text by 25 % in the same idempotent
way (``design_system.py``); here it is a setting.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import QEvent, QObject
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication, QLabel, QWidget

from fpdb_3_legacy.config_gui import DEFAULT_TEXT_SCALE as DEFAULT_SCALE
from fpdb_3_legacy.config_gui import TEXT_SCALES
from fpdb_3_legacy.config_gui import normalize_text_scale as normalize
from fpdb_3_legacy.loggingFpdb import get_logger

__all__ = [
    "DEFAULT_SCALE",
    "FIXED_SIZE_PROPERTY",
    "TEXT_SCALES",
    "apply",
    "css_size",
    "current",
    "keep_text_size",
    "normalize",
    "scale_css",
    "scale_plot",
    "scale_widget",
    "scaled_font",
    "scaled_px",
]

log = get_logger("text_scale")

#: Set on a widget (or an ancestor) whose text keeps its size: the HUD previews.
FIXED_SIZE_PROPERTY = "fpdb_fixed_text_size"

_BASE_FONT_PROPERTY = "fpdb_base_font"
_ORIGINAL_STYLE = "fpdb_unscaled_stylesheet"
_SCALED_STYLE = "fpdb_scaled_stylesheet"
_ORIGINAL_TEXT = "fpdb_unscaled_text"
_SCALED_TEXT = "fpdb_scaled_text"

_FONT_SIZE = re.compile(r"(font-size\s*:\s*)(\d+(?:\.\d+)?)(px|pt)\b", re.IGNORECASE)
_SIZE = re.compile(r"\s*(\d+(?:\.\d+)?)(px|pt)\s*", re.IGNORECASE)


@dataclass
class _State:
    """The factor in effect, and the widget scaler installed while it is not 100 %."""

    factor: float = DEFAULT_SCALE
    scaler: QObject | None = None


_STATE = _State()


def current() -> float:
    """The factor in effect."""
    return _STATE.factor


def _scaled_number(value: float, unit: str, factor: float) -> str:
    size = value * factor
    # Pixels are whole on screen; points keep a decimal (10.35pt reads as 10.4pt).
    return f"{round(size):d}{unit}" if unit.lower() == "px" else f"{round(size, 1):g}{unit}"


def scale_css(css: str, factor: float | None = None) -> str:
    """``css`` with every ``font-size: Npx|pt`` multiplied by ``factor`` (default: current).

    Pure: call it on the unscaled text, never on its own output.
    """
    factor = _STATE.factor if factor is None else factor
    if not css or factor == DEFAULT_SCALE or "font-size" not in css.lower():
        return css
    return _FONT_SIZE.sub(lambda m: f"{m[1]}{_scaled_number(float(m[2]), m[3], factor)}", css)


def css_size(size: str, factor: float | None = None) -> str:
    """One CSS size, ``"9pt"`` or ``"11px"``, at the current factor."""
    factor = _STATE.factor if factor is None else factor
    match = _SIZE.fullmatch(size or "")
    if not match or factor == DEFAULT_SCALE:
        return size
    return _scaled_number(float(match[1]), match[2], factor)


def scaled_px(pixels: float, factor: float | None = None) -> int:
    """A pixel size at the current factor."""
    factor = _STATE.factor if factor is None else factor
    return round(pixels * factor)


def keep_text_size(widget: QWidget) -> None:
    """Leave the text of ``widget`` and its children at their own size (HUD previews)."""
    widget.setProperty(FIXED_SIZE_PROPERTY, True)


def _keeps_size(widget: QWidget) -> bool:
    # Unbound Qt calls: some pages keep their own ``parent`` attribute (the graph
    # viewers set ``self.parent = parent``), which would hide QObject.parent().
    node: QObject | None = widget
    while node is not None:
        if QObject.property(node, FIXED_SIZE_PROPERTY):
            return True
        node = QObject.parent(node)
    return False


def _rescale(current_value: str, scaled_value: Any, original_value: Any) -> tuple[str, str]:
    """The unscaled value, and what to show at the current factor.

    What is shown now is our own last output while it equals ``scaled_value``:
    then its source is ``original_value``. Anything else was set by the code
    since, and is the new unscaled value.
    """
    original = original_value if scaled_value is not None and current_value == scaled_value else current_value
    original = original if isinstance(original, str) else current_value
    return original, scale_css(original)


def scale_widget(widget: QWidget) -> None:
    """Show ``widget``'s own stylesheet, and a label's rich text, at the current factor."""
    if _keeps_size(widget):
        return
    prop, set_prop = QObject.property, QObject.setProperty
    style = QWidget.styleSheet(widget)
    if style or prop(widget, _ORIGINAL_STYLE):
        original, scaled = _rescale(style, prop(widget, _SCALED_STYLE), prop(widget, _ORIGINAL_STYLE))
        set_prop(widget, _ORIGINAL_STYLE, original)
        set_prop(widget, _SCALED_STYLE, scaled)
        if scaled != style:
            QWidget.setStyleSheet(widget, scaled)
    if isinstance(widget, QLabel):
        text = QLabel.text(widget)
        if "font-size" in text or prop(widget, _ORIGINAL_TEXT):
            original, scaled = _rescale(text, prop(widget, _SCALED_TEXT), prop(widget, _ORIGINAL_TEXT))
            set_prop(widget, _ORIGINAL_TEXT, original)
            set_prop(widget, _SCALED_TEXT, scaled)
            if scaled != text:
                QLabel.setText(widget, scaled)


_PLOT_LABELS = "_fpdb_unscaled_plot_labels"


def _rescaled_text(current_text: str, kept: dict[str, str], key: str, scale: Any) -> str:
    """``current_text`` at the factor, from the unscaled text kept under ``key``."""
    if kept.get(f"{key}:scaled") != current_text:
        kept[key] = current_text  # set by the code since: the new unscaled text
    scaled = scale(kept[key])
    kept[f"{key}:scaled"] = scaled
    return scaled


def scale_plot(plot: Any) -> None:
    """A pyqtgraph plot's title and axis labels at the current factor.

    They are graphics items, not widgets, so the widget filter never sees them.
    Like a widget's stylesheet, the text the viewer set is kept on the plot item
    and every call scales from it: drawing a graph, then changing the size any
    number of times, never compounds.
    """
    get_item = getattr(plot, "getPlotItem", None)
    item = get_item() if callable(get_item) else plot
    if item is None:  # a plot widget that was closed: its plot item is gone
        return
    kept = getattr(item, _PLOT_LABELS, None)
    if kept is None:
        kept = {}
        setattr(item, _PLOT_LABELS, kept)
    title_label = getattr(item, "titleLabel", None)
    title = getattr(title_label, "text", "") if title_label is not None else ""
    if isinstance(title, str) and "font-size" in title:
        scaled_title = _rescaled_text(title, kept, "title", scale_css)
        if scaled_title != title:
            item.setTitle(scaled_title)
    # The axes the plot has (PlotItem.axes: name -> {"item": AxisItem, ...}).
    axes = getattr(item, "axes", None)
    for name, entry in axes.items() if isinstance(axes, dict) else ():
        axis = entry.get("item") if isinstance(entry, dict) else None
        style = getattr(axis, "labelStyle", None)
        if axis is None or not isinstance(style, dict) or not isinstance(style.get("font-size"), str):
            continue
        size = style["font-size"]
        scaled_size = _rescaled_text(size, kept, f"axis:{name}", css_size)
        if scaled_size != size:
            axis.setLabel(axis.labelText, units=axis.labelUnits, **dict(style, **{"font-size": scaled_size}))


class _WidgetScaler(QObject):  # pylint: disable=too-few-public-methods  # an event filter
    """Scales each widget's own sizes when it is polished or its stylesheet changes."""

    def __init__(self, parent: QObject) -> None:
        super().__init__(parent)
        self._busy = False

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802 # pylint: disable=invalid-name  # Qt override
        if (
            not self._busy
            and event.type() in (QEvent.Type.Polish, QEvent.Type.StyleChange)
            and isinstance(watched, QWidget)
        ):
            self._busy = True  # setStyleSheet below sends this widget a StyleChange
            try:
                scale_widget(watched)
            except RuntimeError:  # a widget being destroyed
                pass
            finally:
                self._busy = False
        return False


def scaled_font(base: QFont, factor: float) -> QFont:
    """``base`` at ``factor``, in the unit it was given in."""
    font = QFont(base)
    if base.pointSizeF() > 0:
        font.setPointSizeF(base.pointSizeF() * factor)
    elif base.pixelSize() > 0:
        font.setPixelSize(max(1, round(base.pixelSize() * factor)))
    return font


def apply(factor: float, app: QApplication | None = None) -> float:
    """Make ``factor`` the text size of the running application; returns it normalized.

    Idempotent: the application font is scaled from the one Qt started with, and
    every widget from the stylesheet its code set. The theme stylesheet is
    rescaled by ``ThemeManager.apply_legacy_polish``, which the caller runs next.
    """
    _STATE.factor = normalize(factor)
    app = app or QApplication.instance()
    if not isinstance(app, QApplication):
        return _STATE.factor

    base = app.property(_BASE_FONT_PROPERTY)
    if not isinstance(base, str) or not base:
        base = app.font().toString()
        app.setProperty(_BASE_FONT_PROPERTY, base)
    font = QFont()
    font.fromString(base)
    app.setFont(scaled_font(font, _STATE.factor))

    # The filter sees every event of the application: only while there is
    # something to scale, so the default size costs nothing. Installed before
    # the widgets are rescaled, so a stylesheet the theme sets next is caught.
    if _STATE.factor != DEFAULT_SCALE and _STATE.scaler is None:
        _STATE.scaler = _WidgetScaler(app)
        app.installEventFilter(_STATE.scaler)
    elif _STATE.factor == DEFAULT_SCALE and _STATE.scaler is not None:
        app.removeEventFilter(_STATE.scaler)
        _STATE.scaler.deleteLater()
        _STATE.scaler = None

    for widget in app.allWidgets():  # back to the unscaled sizes too, at 100 %
        try:
            scale_widget(widget)
            if callable(getattr(widget, "getPlotItem", None)):
                scale_plot(widget)  # a graph already on screen
        except RuntimeError:
            log.debug("Skipped a widget being destroyed while rescaling text")
    return _STATE.factor
