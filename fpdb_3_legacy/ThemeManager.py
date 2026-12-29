#!/usr/bin/env python
"""ThemeManager.py

Centralized theme manager for fpdb.
Unifies the three theme systems: qt_material, PopupThemes and settings.json.
"""

from __future__ import annotations

import os
import re
import threading
from pathlib import Path
from typing import Any, ClassVar

import defusedxml.ElementTree as ET
from defusedxml.common import DefusedXmlException

from fpdb_3_legacy import color_contrast
from fpdb_3_legacy.filter_density import metrics_for, normalize_density
from fpdb_3_legacy.loggingFpdb import get_logger

log = get_logger("theme_manager")
FPDB_THEME_START = "/* FPDB_LEGACY_THEME_START */"
FPDB_THEME_END = "/* FPDB_LEGACY_THEME_END */"

#: The border width every control of the filter sidebar carries (#1088).
#:
#: It is what makes focus visible without leaning on a colour: the base border is the
#: theme's 8 % hairline, a deliberately faint edge, and keyboard focus repaints the same
#: two pixels solid. The ring appears where there was no readable edge, so the change
#: survives a greyscale screenshot; a control whose indicator was only recoloured would
#: not. Keeping one width also keeps every control the height the density promises.
RING = 2


def _padding(value: str) -> tuple[int, int]:
    """``"2px 6px"`` to ``(2, 6)``: the density metrics spell their padding as CSS does."""
    parts = [int(part.strip().removesuffix("px")) for part in value.split() if part.strip()]
    if len(parts) == 1:
        return parts[0], parts[0]
    if len(parts) >= 2:
        return parts[0], parts[1]
    return 0, 0


# Custom themes directory
CUSTOM_THEMES_DIR = Path.home() / ".fpdb" / "themes"
# Themes shipped with fpdb, beside qt_material's own (#950).
BUNDLED_THEMES_DIR = Path(__file__).resolve().parent / "themes"
DEFAULT_QT_THEME = "dark_purple.xml"

#: The colours a theme file may set beyond qt_material's seven (#950): the
#: money and graph colours, otherwise fixed per dark or light mode, and the
#: surfaces and secondary texts otherwise derived from those seven -- qt_material
#: has one colour for the accent and the selection, where a design may want a
#: quiet selection and a bright accent. Each is still made to read on what it is
#: drawn over, as the derived colour would be. A theme without them looks as it
#: always did.
THEME_COLOR_ROLES = (
    "base",
    "panel",
    "muted_text",
    "accent_text",
    "accent_indicator",
    "table_header",
    "table_header_hover",
    "table_header_text",
    "graph_up",
    "graph_down",
    "graph_ev",
    "graph_showdown",
    "graph_nonshowdown",
    "graph_hands",
    "sidebar",
    "sidebar_panel",
    "app_header",
    "surface",
    "surface_panel",
    "border",
    "grid",
    "selection",
)


class ThemeManager:  # pylint: disable=too-many-public-methods  # the themes' whole public API
    """Centralized theme manager for fpdb.

    Manages synchronization between:
    - qt_material themes (main application theme)
    - PopupThemes (HUD popup windows)
    - XML Configuration (persistence)
    """

    _instance: ClassVar[ThemeManager | None] = None
    _lock = threading.RLock()

    # Available qt_material themes (dynamically detected)
    AVAILABLE_QT_THEMES: ClassVar[list[str] | None] = None  # Will be populated on first access

    # Mapping qt_material to popup themes
    QT_TO_POPUP_MAPPING = {
        "dark_purple.xml": "material_dark",
        "dark_amber.xml": "material_dark",
        "dark_blue.xml": "material_dark",
        "dark_cyan.xml": "material_dark",
        "dark_lightgreen.xml": "material_dark",
        "dark_pink.xml": "material_dark",
        "dark_red.xml": "material_dark",
        "dark_teal.xml": "material_dark",
        "dark_yellow.xml": "material_dark",
        "light_amber.xml": "material_light",
        "light_blue.xml": "material_light",
        "light_cyan.xml": "material_light",
        "light_lightgreen.xml": "material_light",
        "light_pink.xml": "material_light",
        "light_purple.xml": "material_light",
        "light_red.xml": "material_light",
        "light_teal.xml": "material_light",
        "light_yellow.xml": "material_light",
        "thecrawler_dark.xml": "material_dark",
        "thecrawler_light.xml": "material_light",
    }

    def __new__(cls):
        with cls._lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
            return cls._instance

    def __init__(self):
        if not hasattr(self, "initialized"):
            self.initialized = False
            self._qt_material_theme = "dark_purple.xml"
            self._popup_theme = "material_dark"
            self._text_scale = 1.0  # application text size (#946), read from the config
            self._filter_density = normalize_density(None)  # filter sidebar density (#951)
            self._config: Any | None = None
            self._main_window = None
            # What apply_saved_theme() last put on screen, None before its first run.
            self._applied_qt_theme: str | None = None
            # Initialize available themes list on first instance
            if ThemeManager.AVAILABLE_QT_THEMES is None:
                ThemeManager.AVAILABLE_QT_THEMES = self._detect_available_themes()

    @staticmethod
    def _color_to_hex(color, fallback: str) -> str:
        """Return a valid #RRGGBB color from a QColor-like object."""
        try:
            if color and color.isValid():
                name = color.name()
                # Contrast is computed on these: anything but #RRGGBB takes the fallback (#945).
                if isinstance(name, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", name):
                    return name
        except AttributeError:
            pass
        return fallback

    @staticmethod
    def _tone(color, factor: int) -> str:
        """Lighten or darken a hex color while keeping a valid Qt stylesheet value."""
        try:
            from PySide6.QtGui import QColor

            qcolor = QColor(color)
            if not qcolor.isValid():
                return color
            return qcolor.lighter(factor).name() if factor >= 100 else qcolor.darker(200 - factor).name()
        except (ImportError, TypeError, ValueError):
            return color

    @staticmethod
    def _is_dark(color: str) -> bool:
        try:
            from PySide6.QtGui import QColor

            return QColor(color).lightness() < 128
        except (ImportError, TypeError, ValueError):
            return True

    @staticmethod
    def _readable_text_for(background: str) -> str:
        """Near-white or near-black text, whichever reads on ``background`` (#945)."""
        return color_contrast.text_on(background)

    @staticmethod
    def _rgb(color: str) -> tuple[int, int, int]:
        return color_contrast.rgb(color)

    @staticmethod
    def _relative_luminance(color: str) -> float:
        """WCAG relative luminance of a #RRGGBB color."""
        return color_contrast.relative_luminance(color)

    @staticmethod
    def contrast_ratio(first: str, second: str) -> float:
        """WCAG contrast ratio between two #RRGGBB colors, from 1 to 21."""
        return color_contrast.contrast_ratio(first, second)

    @staticmethod
    def _readable_accent(accent: str, background: str, min_ratio: float = color_contrast.TEXT_MIN) -> str:
        """The accent as text on ``background``: itself, or the nearest shade that reads.

        A light theme's yellow or amber accent is unreadable as text on its
        near-white panels. Mixing it toward black (or white on a dark
        background) keeps the hue while reaching the WCAG ratio.
        """
        return color_contrast.readable_on(accent, background, min_ratio)

    @staticmethod
    def _stylesheet_property(stylesheet: str, selector: str, prop: str) -> str | None:
        """Extract the first hex color property from a Qt stylesheet rule."""
        match = re.search(rf"{re.escape(selector)}\s*\{{(?P<body>.*?)\}}", stylesheet, flags=re.DOTALL)
        if not match:
            return None
        prop_match = re.search(rf"{re.escape(prop)}\s*:\s*(#[0-9a-fA-F]{{6}})", match.group("body"))
        return prop_match.group(1) if prop_match else None

    def _material_stylesheet_colors(self) -> dict[str, str]:
        """Read colors from qt_material's generated stylesheet when available."""
        try:
            from PySide6.QtWidgets import QApplication

            app = QApplication.instance()
            stylesheet = app.styleSheet() if app else ""
            if not isinstance(stylesheet, str):
                stylesheet = ""
        except (ImportError, RuntimeError):
            stylesheet = ""

        if "QtMaterial" not in stylesheet:
            return {}

        text = self._stylesheet_property(stylesheet, "*", "color")
        window = self._stylesheet_property(stylesheet, "QWidget", "background-color")
        accent = re.search(r"selection-background-color\s*:\s*(#[0-9a-fA-F]{6})", stylesheet)
        button = self._stylesheet_property(
            stylesheet,
            "QDateEdit,\nQDateTimeEdit,\nQSpinBox,\nQDoubleSpinBox,\nQTextEdit,\nQLineEdit,\nQPushButton",
            "background-color",
        )

        colors = {}
        if text:
            colors["text"] = text
            colors["window_text"] = text
        if window:
            colors["window"] = window
            colors["base"] = self._tone(window, 78 if self._is_dark(window) else 110)
            colors["button"] = button or window
        if accent:
            colors["accent"] = accent.group(1)
            colors["selection"] = accent.group(1)
        return colors

    def get_legacy_palette(self) -> dict[str, str]:  # pylint: disable=too-many-locals  # one colour per role
        """Return normalized colors derived from the active QApplication palette."""
        try:
            from PySide6.QtGui import QPalette
            from PySide6.QtWidgets import QApplication

            app = QApplication.instance()
            palette = app.palette() if app else None
            if not palette:
                raise RuntimeError("No QApplication palette available")

            window = self._color_to_hex(palette.color(QPalette.ColorRole.Window), "#30363c")
            base = self._color_to_hex(palette.color(QPalette.ColorRole.Base), "#1b2026")
            text = self._color_to_hex(palette.color(QPalette.ColorRole.Text), "#edf2f7")
            window_text = self._color_to_hex(palette.color(QPalette.ColorRole.WindowText), text)
            button = self._color_to_hex(palette.color(QPalette.ColorRole.Button), "#242b32")
            highlight = self._color_to_hex(palette.color(QPalette.ColorRole.Highlight), "#b64fd8")
            highlighted_text = self._color_to_hex(
                palette.color(QPalette.ColorRole.HighlightedText),
                "#ffffff",
            )
        except (ImportError, RuntimeError, AttributeError):
            window = "#30363c"
            base = "#1b2026"
            text = "#edf2f7"
            window_text = text
            button = "#242b32"
            highlight = "#b64fd8"
            highlighted_text = "#ffffff"

        material_colors = self._material_stylesheet_colors()
        # The colours the theme itself sets beyond qt_material's, if any (#950).
        roles = self._active_theme_roles() if material_colors else {}
        window = material_colors.get("window", window)
        base = roles.get("base", material_colors.get("base", base))
        text = material_colors.get("text", text)
        window_text = material_colors.get("window_text", window_text)
        button = material_colors.get("button", button)
        highlight = material_colors.get("accent", highlight)

        dark = self._is_dark(window)
        sidebar = roles.get("sidebar", self._tone(window, 84 if dark else 106))
        sidebar_panel = roles.get("sidebar_panel", self._tone(window, 96 if dark else 102))
        app_header = roles.get("app_header", self._tone(window, 88 if dark else 108))
        surface_panel = roles.get("surface_panel", self._tone(window, 80 if dark else 108))
        panel = roles.get("panel", self._tone(window, 112 if dark else 96))
        field = self._tone(base, 106 if dark else 102)
        # Derived colours made to read on what they are drawn over (#945): the
        # tones alone left white text on amber or cyan selections, a lighter grey
        # than 4.5:1 for secondary text on light themes, and a pale accent as the
        # only mark of a focused field or the current tab.
        readable = color_contrast.readable_on
        table_header, table_header_hover, table_header_text = self._table_header_colors(roles, highlight, dark)
        if color_contrast.contrast_ratio(highlighted_text, highlight) < color_contrast.TEXT_MIN:
            highlighted_text = color_contrast.text_on(highlight)
        muted_text = readable(
            roles.get("muted_text", self._tone(text, 74 if dark else 130)), (window, app_header, surface_panel, sidebar)
        )
        # The rule under the table header separates it from the rows: it is
        # measured on the rows (base), not on the header's own accent tone.
        accent_indicator = readable(
            roles.get("accent_indicator", highlight), (window, panel, field, base), color_contrast.GRAPHIC_MIN
        )
        return {
            "window": window,
            "base": base,
            "app_header": app_header,
            "sidebar": sidebar,
            "sidebar_panel": sidebar_panel,
            # Graph, stats and hands surfaces. They were a fixed #222b32, which
            # only matched dark_teal: grey on every other dark theme, and dark
            # under a light theme whose text and grid are dark too (#712).
            "surface": roles.get("surface", self._tone(window, 84 if dark else 104)),
            "surface_panel": surface_panel,
            "panel": panel,
            "panel_alt": self._tone(window, 126 if dark else 92),
            "button": button,
            "button_hover": self._tone(button, 132 if dark else 92),
            "text": text,
            "muted_text": muted_text,
            "window_text": window_text,
            "accent": highlight,
            "accent_text": self._readable_accent(roles.get("accent_text", highlight), window),
            "accent_indicator": accent_indicator,
            "accent_soft": self._tone(highlight, 64 if dark else 170),
            "accent_hover": self._tone(highlight, 122 if dark else 88),
            "highlighted_text": highlighted_text,
            "table_header": table_header,
            "table_header_hover": table_header_hover,
            "table_header_text": table_header_text,
            "border": roles.get("border", self._tone(window, 150 if dark else 82)),
            "grid": roles.get("grid", self._tone(window, 136 if dark else 88)),
            "input": field,
            "input_hover": self._tone(base, 125 if dark else 96),
            "selection": highlight,
            "selection_soft": roles.get("selection", self._tone(highlight, 78 if dark else 188)),
            "tooltip": self._tone(window, 145 if dark else 92),
            "tooltip_border": self._tone(highlight, 118 if dark else 88),
            **self._graph_colors(roles, dark, surface_panel),
        }

    def _table_header_colors(self, roles: dict[str, str], highlight: str, dark: bool) -> tuple[str, str, str]:
        """The table header, its hover tone and its text, from the theme's roles or the accent (#945, #950).

        Header text first, then a header tone it reads on: a mid-tone accent
        (purple, burnt orange) left neither black nor white at 4.5:1.
        """
        readable = color_contrast.readable_on
        header_text = roles.get("table_header_text", "#f8fafc" if dark else "#101820")
        header = readable(roles.get("table_header", self._tone(highlight, 58 if dark else 180)), header_text)
        hover = readable(roles.get("table_header_hover", self._tone(highlight, 72 if dark else 165)), header_text)
        if "table_header_text" in roles:
            return header, hover, readable(header_text, (header, hover))
        return header, hover, color_contrast.text_on((header, hover))

    @staticmethod
    def _graph_colors(roles: dict[str, str], dark: bool, surface_panel: str) -> dict[str, str]:
        """The money and graph colours: the theme's own (#950), else fpdb's for a dark or light theme.

        A colour the theme sets is made to show on the panels the graphs are
        drawn on, as fpdb's own do: 3:1 for a line, 4.5:1 for profit and loss,
        which are text too. fpdb's own lines are left as they always were.
        """
        defaults = (
            {
                "graph_showdown": "#14a8ff",
                "graph_nonshowdown": "#ff4771",
                "graph_ev": "#f59e3d",
                "graph_hands": "#22c55e",
                "graph_up": "#22c55e",
                "graph_down": "#ef4444",
            }
            if dark
            else {
                "graph_showdown": "#006db4",
                "graph_nonshowdown": "#c91f4a",
                "graph_ev": "#a15c00",
                "graph_hands": "#15803d",
                "graph_up": "#14843b",
                "graph_down": "#b91c1c",
            }
        )
        colors = {role: roles.get(role, default) for role, default in defaults.items()}
        for role in ("graph_showdown", "graph_nonshowdown", "graph_ev", "graph_hands"):
            if role in roles:
                colors[role] = color_contrast.readable_on(colors[role], surface_panel, color_contrast.GRAPHIC_MIN)
        for role in ("graph_up", "graph_down"):
            colors[role] = color_contrast.readable_on(colors[role], surface_panel)
        colors["graph_purple"] = "#a78bfa" if dark else "#7c3aed"
        return colors

    @staticmethod
    def theme_role_colors(theme_file: Path) -> dict[str, str]:
        """The money and graph colours ``theme_file`` sets (:data:`THEME_COLOR_ROLES`), by role.

        Only ``#RRGGBB`` values are taken; anything else, or a file that cannot
        be read, leaves the role to its default.
        """
        try:
            root = ET.fromstring(Path(theme_file).read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, ET.ParseError, DefusedXmlException):
            return {}
        roles = {}
        for element in root.iter("color"):
            name, value = element.get("name"), (element.text or "").strip()
            if name in THEME_COLOR_ROLES and re.fullmatch(r"#[0-9a-fA-F]{6}", value):
                roles[name] = value.lower()
        return roles

    def theme_file(self, theme_name: str) -> Path | None:
        """The file of a custom, bundled or qt_material theme, the user's own first; None if none."""
        candidate = Path(theme_name)
        if candidate.is_absolute():
            return candidate if candidate.is_file() else None
        for directory in (CUSTOM_THEMES_DIR, BUNDLED_THEMES_DIR, self._qt_material_themes_dir()):
            if directory is not None and (directory / theme_name).is_file():
                return directory / theme_name
        return None

    @staticmethod
    def _qt_material_themes_dir() -> Path | None:
        import importlib.util

        spec = importlib.util.find_spec("qt_material")
        if spec is None or spec.origin is None:
            return None
        return Path(spec.origin).parent / "themes"

    def _active_theme_roles(self) -> dict[str, str]:
        """The roles set by the theme qt_material last applied, which it names in ``QTMATERIAL_THEME``."""
        applied = os.environ.get("QTMATERIAL_THEME")
        theme_file = self.theme_file(applied) if applied else None
        return self.theme_role_colors(theme_file) if theme_file else {}

    def get_theme_colors(self) -> dict[str, str]:
        """Return colors used by the legacy graph viewers (PyQtGraph since #228)."""
        colors = self.get_legacy_palette()
        return {
            "background": colors["surface_panel"],
            "foreground": colors["window_text"],
            "grid": colors["grid"],
            "line_up": colors["graph_up"],
            "line_down": colors["graph_down"],
            "line_showdown": colors["graph_showdown"],
            "line_nonshowdown": colors["graph_nonshowdown"],
            "line_ev": colors["graph_ev"],
            "line_hands": colors["graph_hands"],
        }

    def build_legacy_app_stylesheet(self) -> str:
        """fpdb's polish over qt_material, at the application text size (#946)."""
        from fpdb_3_legacy import text_scale

        return text_scale.scale_css(self._legacy_app_stylesheet())

    def _legacy_app_stylesheet(self) -> str:
        """Build fpdb-specific Qt polish on top of qt_material."""
        c = self.get_legacy_palette()
        surface_alt = self._tone(c["surface_panel"], 112 if self._is_dark(c["surface_panel"]) else 90)
        hairline = "rgba(255, 255, 255, 0.08)" if self._is_dark(c["window"]) else "rgba(0, 0, 0, 0.08)"
        return f"""
            {FPDB_THEME_START}
            QMainWindow, QDialog {{
                background-color: {c["window"]};
                color: {c["window_text"]};
            }}
            QStatusBar {{
                background-color: {c["app_header"]};
                color: {c["window_text"]};
                border-top: 1px solid {c["border"]};
                font-weight: 600;
            }}
            /* qt_material writes button labels in the raw accent, unreadable
               when a light theme's accent is yellow or amber (#712). */
            QPushButton, QPushButton:flat {{
                color: {c["accent_text"]};
            }}
            QWidget#customTitleBar {{
                background-color: {c["app_header"]};
                border-bottom: 1px solid {c["border"]};
            }}
            QLabel#customTitleBarLabel {{
                color: {c["muted_text"]};
                font-weight: 700;
            }}
            QPushButton#titleBarButton {{
                background-color: transparent;
                color: {c["accent_text"]};
                border: 1px solid {c["accent_indicator"]};
                border-radius: 4px;
                padding: 0;
                font-weight: 700;
                min-width: 20px;
                min-height: 20px;
            }}
            QPushButton#titleBarButton:hover {{
                background-color: {c["accent"]};
                color: {c["highlighted_text"]};
            }}
            QTabWidget::pane {{
                border: 1px solid {c["border"]};
                border-radius: 6px;
                background-color: {c["window"]};
                top: -1px;
            }}
            QTabBar::tab {{
                background: transparent;
                color: {c["muted_text"]};
                border: 0;
                border-bottom: 2px solid transparent;
                padding: 9px 18px;
                margin: 0 3px;
                font-weight: 700;
                text-transform: uppercase;
            }}
            QTabBar::tab:selected {{
                color: {c["accent_text"]};
                border-bottom-color: {c["accent_indicator"]};
            }}
            QTabBar::tab:hover {{
                color: {c["window_text"]};
                background-color: {c["panel"]};
            }}
            QFrame, QScrollArea, QAbstractScrollArea {{
                border-color: {c["border"]};
            }}
            QScrollArea#filterSidebar {{
                background-color: {c["sidebar"]};
                border: 0;
                border-right: 1px solid {c["border"]};
            }}
            QScrollArea#filterSidebar > QWidget > QWidget {{
                background-color: {c["sidebar"]};
            }}
            QFrame#graphSurface, QFrame#statsSurface, QFrame#handsSurface {{
                background-color: {c["surface"]};
                border: 1px solid {c["border"]};
                border-radius: 6px;
            }}
            QFrame#graphCanvasPanel {{
                background-color: {c["surface_panel"]};
                border: 0;
                border-radius: 4px;
            }}
            /* The applied-filter bar paints its own ground (#1124). It is the top of a
               report's results pane, and some of those panes paint themselves with the
               graph canvas' colour rather than the theme's surface. The bar took then
               whatever was behind it -- on a light theme, the theme's ink landed on a
               near-black band at 2.2:1 -- so it is given a ground here instead, the same
               one on every report however its pane is painted. */
            QWidget#activeFilterBar {{
                background-color: {c["surface"]};
                border: 0;
            }}
            /* The way out of the filter sidebar, in the bar's first place. A button with
               its own field and ring: its ink is the theme's text on the theme's input, a
               pair the theme test already holds at 4.5:1, so it reads whatever the bar is
               drawn on. The states keep the bar's hairline two pixels and change what
               fills them -- hover lightens the field and the ring becomes the accent
               indicator, focus makes the ring solid ink, pressed inverts the pair -- so
               hover and focus survive a greyscale screenshot (#1088, #1124). */
            QToolButton#filterSidebarToggle {{
                background-color: {c["input"]};
                color: {c["text"]};
                border: {RING}px solid {hairline};
                border-radius: 4px;
                /* The ring is the vertical room kept from qt_material's padding, so the
                   bar keeps the height it had before it had a button in it (#1124). */
                padding: {3 - RING}px 6px;
                font-weight: 600;
            }}
            QToolButton#filterSidebarToggle:hover {{
                background-color: {c["input_hover"]};
                border-color: {c["accent_indicator"]};
            }}
            QToolButton#filterSidebarToggle:focus {{
                border-color: {c["text"]};
            }}
            QToolButton#filterSidebarToggle:pressed {{
                background-color: {c["accent"]};
                color: {c["highlighted_text"]};
            }}
            /* The chips of the applied filters and the report's own actions. They took
               their ground from palette(base), the system's palette, under the theme's
               ink: white on white for a dark theme on a light system. Both come from the
               theme here, the pair the toggle is drawn with (#1385). */
            QToolButton#filterChip, QLabel#filterChipFixed, QToolButton#filterBarAction {{
                background-color: {c["input"]};
                color: {c["text"]};
                border: 1px solid {c["border"]};
                border-radius: 10px;
                padding: 1px 8px;
            }}
            QToolButton#filterBarAction {{
                border-radius: 4px;
            }}
            QToolButton#filterChip:hover, QToolButton#filterBarAction:hover {{
                background-color: {c["input_hover"]};
                border-color: {c["accent_indicator"]};
            }}
            QToolButton#filterChip:focus, QToolButton#filterBarAction:focus {{
                border-color: {c["text"]};
            }}
            QToolButton#filterChip:pressed, QToolButton#filterBarAction:pressed {{
                background-color: {c["accent"]};
                color: {c["highlighted_text"]};
            }}
            /* Results overview (Tourney Stats): titles, summary cards,
               segmented group-by buttons and the drill-down breadcrumb. */
            QLabel#viewTitle {{
                color: {c["window_text"]};
                font-size: 16px;
                font-weight: 700;
            }}
            QLabel#mutedLabel {{
                color: {c["muted_text"]};
            }}
            QLabel#totalsLabel {{
                color: {c["window_text"]};
                font-weight: 600;
            }}
            QFrame#kpiCard {{
                background-color: {c["surface_panel"]};
                border: 1px solid {c["border"]};
                border-radius: 6px;
            }}
            QLabel#kpiTitle {{
                color: {c["muted_text"]};
                font-size: 11px;
                font-weight: 700;
            }}
            QLabel#kpiValue {{
                color: {c["window_text"]};
                font-size: 18px;
                font-weight: 700;
            }}
            QLabel#kpiValue[tone="up"] {{
                color: {c["graph_up"]};
            }}
            QLabel#kpiValue[tone="down"] {{
                color: {c["graph_down"]};
            }}
            QToolButton#segmentButton {{
                background-color: {c["panel"]};
                color: {c["window_text"]};
                border: 1px solid {c["border"]};
                border-radius: 0;
                padding: 6px 14px;
                margin-left: -1px;
                font-weight: 600;
            }}
            QToolButton#segmentButton:hover {{
                background-color: {c["panel_alt"]};
            }}
            QToolButton#segmentButton:checked {{
                background-color: {c["accent"]};
                color: {c["highlighted_text"]};
                border-color: {c["accent"]};
            }}
            QFrame#breadcrumbBar {{
                background-color: {c["panel"]};
                border: 1px solid {c["border"]};
                border-left: 3px solid {c["accent_indicator"]};
                border-radius: 6px;
            }}
            QToolButton#breadcrumbBack {{
                background-color: transparent;
                color: {c["window_text"]};
                border: 0;
                padding: 2px 8px;
                font-weight: 700;
            }}
            QToolButton#breadcrumbBack:hover {{
                background-color: {c["panel_alt"]};
                border-radius: 4px;
            }}
            QLabel#breadcrumbLabel {{
                color: {c["window_text"]};
            }}
            QSplitter::handle {{
                background-color: {c["border"]};
                margin: 0;
            }}
            QSplitter::handle:hover {{
                background-color: {c["accent"]};
            }}
            QTableView, QTableWidget, QTreeView, QTreeWidget {{
                background-color: {c["base"]};
                alternate-background-color: {c["panel"]};
                color: {c["text"]};
                gridline-color: {c["grid"]};
                border: 1px solid {c["border"]};
                border-radius: 6px;
                selection-background-color: {c["selection"]};
                selection-color: {c["highlighted_text"]};
            }}
            QFrame#graphSurface QTableView, QFrame#statsSurface QTableView, QFrame#handsSurface QTableView {{
                background-color: {c["surface_panel"]};
                alternate-background-color: {surface_alt};
            }}
            QTableView::item, QTableWidget::item, QTreeView::item, QTreeWidget::item {{
                padding: 6px 8px;
            }}
            QTableView::item:hover, QTableWidget::item:hover, QTreeView::item:hover, QTreeWidget::item:hover {{
                background-color: {c["panel_alt"]};
            }}
            /* Lists alternate too (apply_legacy_polish), over the system palette's
               ground when none is set: #989898 on a dark macOS. The selection
               comes with it: qt_material's 20 % accent tint is too dark over the
               alternate ground for a light theme's text, and its focused pair
               reads 2.77:1 on light_blue (#1151). */
            QListView {{
                alternate-background-color: {c["panel"]};
            }}
            QListView::item:selected, QListView::item:selected:focus {{
                background-color: {c["selection"]};
                color: {c["highlighted_text"]};
                selection-background-color: {c["selection"]};
                selection-color: {c["highlighted_text"]};
            }}
            /* A list's check mark keeps one ground and one icon in every state: the
               accent does not show on the selection, nor does qt_material's inverted
               icon on a light theme's. */
            QListView::indicator:checked, QListView::indicator:checked:selected,
            QListView::indicator:checked:selected:active {{
                background-color: {c["base"]};
                image: url(icon:/primary/checklist.svg);
            }}
            QListView::indicator:indeterminate, QListView::indicator:indeterminate:selected,
            QListView::indicator:indeterminate:selected:active {{
                background-color: {c["base"]};
                image: url(icon:/primary/checklist_indeterminate.svg);
            }}
            /* qt_material styles table check boxes but not tree ones, and the
               macOS style draws none under a stylesheet: a tree's boxes were
               invisible there (#662). Same icons as qt_material's tables. */
            QTreeView::indicator {{
                width: 18px;
                height: 18px;
            }}
            QTreeView::indicator:unchecked {{
                image: url(icon:/primary/checkbox_unchecked.svg);
            }}
            QTreeView::indicator:checked {{
                image: url(icon:/primary/checkbox_checked.svg);
            }}
            QTreeView::indicator:indeterminate {{
                image: url(icon:/primary/checkbox_indeterminate.svg);
            }}
            /* A selected row, focused or not, in the theme's selection pair: qt_material
               lays 20 % of the accent under the ordinary text, 1.33:1 on dark_teal, and
               its focused pair reads 2.77:1 on light_blue (#1151). After the hover rule,
               which would otherwise take the ground and leave the ink. */
            QTableView::item:selected, QTableView::item:selected:focus,
            QTreeView::item:selected, QTreeView::item:selected:focus {{
                background-color: {c["selection"]};
                color: {c["highlighted_text"]};
                selection-background-color: {c["selection"]};
                selection-color: {c["highlighted_text"]};
            }}
            /* The check boxes are drawn in the accent, which is the selection: there they
               keep the ground of a plain row, and the icon that shows on it. */
            QTableView::indicator:selected, QTreeView::indicator:selected {{
                background-color: {c["base"]};
            }}
            QTableView::indicator:enabled:checked:selected:active {{
                image: url(icon:/primary/checkbox_checked.svg);
            }}
            QTableView::indicator:enabled:unchecked:selected:active {{
                image: url(icon:/primary/checkbox_unchecked.svg);
            }}
            QTableView::indicator:enabled:indeterminate:selected:active {{
                image: url(icon:/primary/checkbox_indeterminate.svg);
            }}
            QHeaderView::section {{
                background-color: {c["table_header"]};
                color: {c["table_header_text"]};
                border: 0;
                border-right: 1px solid {c["border"]};
                border-bottom: 2px solid {c["accent_indicator"]};
                padding: 8px 10px;
                font-weight: 700;
                text-transform: uppercase;
            }}
            QHeaderView::section:hover {{
                background-color: {c["table_header_hover"]};
                color: {c["table_header_text"]};
            }}
            QGroupBox {{
                border: 1px solid {c["border"]};
                border-radius: 7px;
                margin-top: 13px;
                padding: 12px;
                background-color: {c["panel"]};
            }}
            QGroupBox::title {{
                subcontrol-origin: margin;
                left: 10px;
                padding: 0 4px;
                color: {c["accent_text"]};
                font-weight: 700;
            }}
            QLineEdit, QTextEdit, QPlainTextEdit, QComboBox, QDateEdit, QSpinBox {{
                background-color: {c["input"]};
                color: {c["text"]};
                border: 1px solid {c["border"]};
                border-radius: 5px;
                padding: 4px 8px;
                min-height: 28px;
                selection-background-color: {c["selection"]};
                selection-color: {c["highlighted_text"]};
            }}
            QComboBox QAbstractItemView {{
                background-color: {c["input"]};
                color: {c["text"]};
                border: 1px solid {c["border"]};
                border-radius: 5px;
                padding: 4px;
                selection-background-color: {c["selection"]};
                selection-color: {c["highlighted_text"]};
                outline: 0px;
            }}
            QComboBox QAbstractItemView::item {{
                min-height: 24px;
                padding: 2px 8px;
            }}
            QLineEdit:hover, QTextEdit:hover, QPlainTextEdit:hover, QComboBox:hover, QDateEdit:hover, QSpinBox:hover {{
                background-color: {c["input_hover"]};
                border-color: {c["accent_indicator"]};
            }}
            QToolTip {{
                background-color: {c["tooltip"]};
                color: {c["window_text"]};
                border: 1px solid {c["tooltip_border"]};
                border-radius: 4px;
                padding: 7px;
            }}
            QMenuBar, QMenu {{
                background-color: {c["panel"]};
                color: {c["window_text"]};
                border-color: {c["border"]};
            }}
            QMenuBar::item:selected, QMenu::item:selected {{
                background-color: {c["selection"]};
                color: {c["highlighted_text"]};
            }}
            QScrollBar:vertical, QScrollBar:horizontal {{
                background: {c["panel"]};
                border: 0;
                margin: 0;
            }}
            QScrollBar:vertical {{
                width: 12px;
            }}
            QScrollBar:horizontal {{
                height: 12px;
            }}
            QScrollBar::handle:vertical, QScrollBar::handle:horizontal {{
                background: {c["border"]};
                border-radius: 6px;
                min-height: 28px;
                min-width: 28px;
            }}
            QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover {{
                background: {c["accent"]};
            }}
            QScrollBar::add-line, QScrollBar::sub-line,
            QScrollBar::add-page, QScrollBar::sub-page {{
                background: transparent;
                border: 0;
            }}
            {FPDB_THEME_END}
        """

    def build_filter_stylesheet(self, density: str | None = None) -> str:
        """Build theme-aware styling for the legacy filter sidebar.

        Unscaled: it is a widget's own stylesheet, which ``text_scale`` scales
        with every other widget's (#946). Scaling it here too would compound.
        """
        m = metrics_for(self._filter_density if density is None else density)
        c = self.get_legacy_palette()
        dark = self._is_dark(c["window"])
        # Every colour comes from the theme: fixed dark greys here made the
        # sidebar grey on any dark theme but dark_teal (#712).
        sidebar = c["sidebar"]
        card = c["sidebar_panel"]
        card_hover = c["panel_alt"]
        input_bg = c["input"]
        text = c["text"]
        muted = c["muted_text"]
        accent = c["accent"]
        accent_hover = c["accent_hover"]
        accent_panel = c["accent_soft"]
        # The accent as text, on the background it is drawn over.
        heading = self._readable_accent(accent, sidebar)
        group_title = self._readable_accent(accent_hover, sidebar)
        hover_text = self._readable_accent(accent, card_hover)
        on_accent = self._readable_text_for(accent)
        on_accent_hover = self._readable_text_for(accent_hover)
        on_accent_panel = self._readable_text_for(accent_panel)

        # Transparent border styles that scale naturally with dark/light themes
        border_rgba = "rgba(255, 255, 255, 0.08)" if dark else "rgba(0, 0, 0, 0.08)"
        # Heights are content heights: the density's control height, minus the border and
        # the padding Qt adds around it, is what a control of that height needs (#1088).
        input_min = max(m.control_height - 2 * _padding(m.control_padding)[0] - 2 * RING, 12)
        row_min = max(m.control_height - 2 * _padding(m.row_padding)[0] - 2 * RING, 12)
        primary_min = m.control_height - 2 * RING
        secondary_min = m.button_height

        return f"""
            QWidget {{
                background-color: {sidebar};
                color: {text};
                font-size: 13px;
            }}
            /* Labels and plain containers sit on their card: painting them
               with the sidebar colour drew a darker box behind "Min # Hands:",
               the dates and each site row (#712). */
            QLabel, QGroupBox .QWidget, QGroupBox .QFrame {{
                background-color: transparent;
            }}

            /* Flat sections (#951): a subtle divider instead of a framed card. */
            QGroupBox {{
                border: none;
                border-top: 1px solid {border_rgba};
                border-radius: 0;
                padding: 4px 0 2px 0;
                background-color: transparent;
                margin-top: 2px;
            }}
            QGroupBox::title {{
                subcontrol-origin: margin;
                subcontrol-position: top left;
                padding: 0 2px;
                color: {group_title};
                font-weight: bold;
                font-size: 11px;
                background-color: transparent;
            }}

            /* A criterion's name, in the label column of its row (#1088). It sits at the
               top of the row, so it lines up with the first control however tall the card
               beside it is. */
            QLabel#filterTitle {{
                background-color: transparent;
                color: {heading};
                border: none;
                border-radius: 0;
                /* Top only: the name sits on the first line of the control beside it. */
                padding: {m.margin // 2 + 7}px 0 0 0;
                font-weight: 700;
                font-size: 11px;
                margin: 0;
            }}

            /* One action runs the report: the one whose callback loads it (#1088). */
            #filterSidebar QPushButton {{
                background-color: {input_bg};
                color: {text};
                border: {RING}px solid {border_rgba};
                border-radius: 4px;
                padding: 0 8px;
                font-weight: 600;
                font-size: 11px;
                min-height: {secondary_min}px;
            }}
            #filterSidebar QPushButton:hover {{
                background-color: {card_hover};
                border-color: {accent};
                color: {hover_text};
            }}
            #filterSidebar QPushButton:focus {{
                border-color: {heading};
            }}
            #filterSidebar QPushButton#filterPrimary {{
                background-color: {accent};
                color: {on_accent};
                border: {RING}px solid transparent;
                border-radius: 5px;
                padding: 0 12px;
                font-weight: 700;
                font-size: 12px;
                min-height: {primary_min}px;
            }}
            #filterSidebar QPushButton#filterPrimary:hover {{
                background-color: {accent_hover};
                color: {on_accent_hover};
            }}
            #filterSidebar QPushButton#filterPrimary:pressed {{
                background-color: {accent_panel};
                color: {on_accent_panel};
            }}
            #filterSidebar QPushButton#filterPrimary:focus {{
                border-color: {on_accent};
            }}

            /* Reset, and any other action of the report: quiet, and shorter than Apply. */
            #filterSidebar QPushButton#filterSecondary, #filterSidebar QPushButton#filterReset {{
                background-color: transparent;
                color: {text};
                border: {RING}px solid {border_rgba};
                font-weight: 600;
            }}
            #filterSidebar QPushButton#filterSecondary:hover, #filterSidebar QPushButton#filterReset:hover {{
                background-color: {card_hover};
                border-color: {accent};
                color: {hover_text};
            }}
            #filterSidebar QPushButton#filterSecondary:focus, #filterSidebar QPushButton#filterReset:focus {{
                border-color: {heading};
            }}

            /* The folded group of criteria (#1088): a quiet toggle, not a heading. */
            #filterSidebar QToolButton#filterGroupToggle {{
                background-color: transparent;
                color: {heading};
                border: {RING}px solid transparent;
                border-radius: 4px;
                padding: 0 4px;
                font-weight: 700;
                font-size: 11px;
                min-height: {primary_min}px;
            }}
            #filterSidebar QToolButton#filterGroupToggle:hover {{
                background-color: {card_hover};
                color: {hover_text};
            }}
            #filterSidebar QToolButton#filterGroupToggle:focus {{
                border-color: {heading};
            }}

            /* The closed summary of a multi-select, and the preset bar's menu button. */
            #filterSidebar QToolButton {{
                background-color: {input_bg};
                color: {text};
                border: {RING}px solid {border_rgba};
                border-radius: 5px;
                padding: 0 6px;
                font-weight: 600;
                font-size: 12px;
                min-height: {input_min + 2}px;
            }}
            #filterSidebar QToolButton:hover {{
                border-color: {accent};
            }}
            #filterSidebar QToolButton:focus {{
                border-color: {heading};
            }}

            /* A multi-select has to read as one control that opens a list, not as a
               value printed on the sidebar: its own surface, the accent on hover, and
               a ring on focus whatever the arrow does (#1089). */
            #filterSidebar QToolButton#filterMultiSelect {{
                background-color: {input_bg};
                color: {text};
                border: {RING}px solid {border_rgba};
                border-radius: 5px;
                padding: 0 6px;
                font-weight: 600;
                font-size: 12px;
                min-height: {input_min + 2}px;
            }}
            #filterSidebar QToolButton#filterMultiSelect:hover {{
                background-color: {card_hover};
                border-color: {accent};
                color: {hover_text};
            }}
            #filterSidebar QToolButton#filterMultiSelect:focus {{
                border: {RING}px solid {heading};
                color: {heading};
            }}
            #filterSidebar QToolButton#filterMultiSelect:pressed {{
                background-color: {accent_panel};
                color: {on_accent_panel};
            }}

            /* The preset selector keeps the density's control band: the type rule that
               gives every field its height is the one this replaces, so the padding and
               both bounds are repeated here rather than only the look (#1088, #1089). */
            #presetBar QComboBox#presetSelector {{
                background-color: {input_bg};
                color: {text};
                border: {RING}px solid {border_rgba};
                border-radius: 5px;
                padding: {m.control_padding};
                font-weight: 600;
                font-size: 12px;
                min-height: {input_min}px;
                max-height: {input_min}px;
            }}
            #presetBar QComboBox#presetSelector:hover, #presetBar QComboBox#presetSelector:focus {{
                border-color: {accent};
            }}
            #presetBar QToolButton#presetDetailsToggle {{
                background-color: transparent;
                color: {heading};
                border: {RING}px solid transparent;
                border-radius: 4px;
                padding: 0 4px;
                font-weight: 600;
                font-size: 11px;
                min-height: {secondary_min - 4}px;
            }}
            #presetBar QToolButton#presetDetailsToggle:hover {{
                background-color: {card_hover};
                color: {hover_text};
            }}
            #presetBar QToolButton#presetDetailsToggle:focus {{
                border-color: {heading};
            }}
            #presetBar QLabel#presetDetail {{
                background-color: transparent;
                color: {muted};
                border-left: 2px solid {border_rgba};
                padding: 0 0 0 6px;
                font-size: 11px;
            }}

            /* Boutons secondaires / options (à l'intérieur des cadres) */
            #filterSidebar QGroupBox QPushButton {{
                background-color: {input_bg};
                color: {text};
                border: {RING}px solid {border_rgba};
                border-radius: 4px;
                padding: 0 6px;
                font-weight: 600;
                font-size: 11px;
                min-height: {secondary_min}px;
            }}
            #filterSidebar QGroupBox QPushButton:hover {{
                background-color: {card_hover};
                border-color: {accent};
                color: {hover_text};
            }}
            #filterSidebar QGroupBox QPushButton:pressed {{
                background-color: {accent_panel};
                color: {on_accent_panel};
            }}
            #filterSidebar QGroupBox QPushButton:focus {{
                border-color: {heading};
            }}

            /* Cases à cocher et boutons radio modernisés */
            QCheckBox, QRadioButton {{
                spacing: 6px;
                padding: {m.row_padding};
                color: {text};
                font-size: 12px;
                border: {RING}px solid transparent;
                border-radius: 4px;
                background: transparent;
                font-weight: 600;
                min-height: {row_min}px;
            }}
            QCheckBox:hover, QRadioButton:hover {{
                background-color: {card_hover};
            }}
            QCheckBox:focus, QRadioButton:focus {{
                border-color: {heading};
            }}
            QCheckBox::indicator {{
                width: 14px;
                height: 14px;
                border: 2px solid {border_rgba};
                border-radius: 3px;
                background-color: {input_bg};
            }}
            QCheckBox::indicator:hover {{
                border-color: {accent};
            }}
            QCheckBox::indicator:checked {{
                background-color: {accent};
                border-color: {accent};
                image: url("data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='white' stroke-width='3' stroke-linecap='round' stroke-linejoin='round'><polyline points='20 6 9 17 4 12'/></svg>");
            }}
            QRadioButton::indicator {{
                width: 16px;
                height: 16px;
                border: 2px solid {border_rgba};
                border-radius: 9px;
                background-color: {input_bg};
            }}
            QRadioButton::indicator:hover {{
                border-color: {accent};
            }}
            QRadioButton::indicator:checked {{
                background-color: {accent};
                border-color: {accent};
                image: url("data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24'><circle cx='12' cy='12' r='6' fill='white'/></svg>");
            }}

            /* Champs de saisie. The height is the density's control height, padding and
               ring included, so a row of them lines up with the check boxes beside it (#1088). */
            QComboBox, QDateEdit, QSpinBox, QLineEdit {{
                background-color: {input_bg};
                border: {RING}px solid {border_rgba};
                border-radius: 5px;
                padding: {m.control_padding};
                color: {text};
                font-size: 12px;
                font-weight: 600;
                min-width: 60px;
                min-height: {input_min}px;
                /* A spin box asks for room for two stacked buttons, 33px at the compact
                   font, which is taller than the row it belongs to (#1088). The maximum
                   is what keeps it in the band the density promises; the buttons still
                   draw, smaller, and the value stays editable. */
                max-height: {input_min}px;
            }}
            QComboBox:hover, QDateEdit:hover, QSpinBox:hover, QLineEdit:hover {{
                border-color: {accent};
            }}
            QComboBox:focus, QDateEdit:focus, QSpinBox:focus, QLineEdit:focus {{
                border-color: {heading};
            }}
            QComboBox QAbstractItemView {{
                background-color: {input_bg};
                border: {RING}px solid {border_rgba};
                selection-background-color: {accent};
                selection-color: {on_accent};
                color: {text};
                padding: 4px;
                outline: 0px;
            }}
            QComboBox QAbstractItemView::item {{
                min-height: {m.item_height}px;
                padding: 2px 8px;
            }}
            QComboBox:disabled, QDateEdit:disabled, QSpinBox:disabled, QLineEdit:disabled,
            QCheckBox:disabled, QRadioButton:disabled {{
                color: {muted};
                border-color: {border_rgba};
            }}
            QComboBox::drop-down {{
                border: none;
                width: 20px;
            }}

            /* Boutons de sélection numérique (Spin/Date buttons) */
            QDateEdit::up-button, QDateEdit::down-button,
            QSpinBox::up-button, QSpinBox::down-button {{
                subcontrol-origin: border;
                width: 16px;
                border-left: 1px solid {border_rgba};
                background-color: {card};
            }}
            QDateEdit::up-button, QSpinBox::up-button {{
                subcontrol-position: top right;
                border-top-right-radius: 4px;
            }}
            QDateEdit::down-button, QSpinBox::down-button {{
                subcontrol-position: bottom right;
                border-bottom-right-radius: 4px;
            }}
            QDateEdit::up-button:hover, QDateEdit::down-button:hover,
            QSpinBox::up-button:hover, QSpinBox::down-button:hover {{
                background-color: {card_hover};
            }}
            /* Styling the buttons above makes Qt drop the native arrows, which
               then render as a misaligned default indicator. Draw them with
               borders so no image asset is needed. */
            QDateEdit::up-arrow, QSpinBox::up-arrow {{
                width: 0px;
                height: 0px;
                border-left: 4px solid transparent;
                border-right: 4px solid transparent;
                border-bottom: 5px solid {muted};
            }}
            QDateEdit::down-arrow, QSpinBox::down-arrow {{
                width: 0px;
                height: 0px;
                border-left: 4px solid transparent;
                border-right: 4px solid transparent;
                border-top: 5px solid {muted};
            }}
            QDateEdit::up-arrow:hover, QSpinBox::up-arrow:hover {{
                border-bottom-color: {text};
            }}
            QDateEdit::down-arrow:hover, QSpinBox::down-arrow:hover {{
                border-top-color: {text};
            }}
            QDateEdit::up-arrow:disabled, QDateEdit::down-arrow:disabled,
            QSpinBox::up-arrow:disabled, QSpinBox::down-arrow:disabled {{
                border-bottom-color: {border_rgba};
                border-top-color: {border_rgba};
            }}

            /* Calendar popup. QCalendarWidget keeps its own light palette on
               its inner views unless each part is styled explicitly, so under
               the dark theme the grid and navigation bar were unreadable. */
            QCalendarWidget QWidget {{
                alternate-background-color: {card};
                background-color: {sidebar};
                color: {text};
            }}
            QCalendarWidget QToolButton {{
                background-color: transparent;
                color: {text};
                font-weight: bold;
                border: none;
                border-radius: 4px;
                padding: 4px 8px;
                margin: 2px;
            }}
            QCalendarWidget QToolButton:hover {{
                background-color: {card_hover};
            }}
            QCalendarWidget QToolButton::menu-indicator {{
                image: none;
            }}
            QCalendarWidget QMenu {{
                background-color: {card};
                color: {text};
                border: 1px solid {border_rgba};
            }}
            QCalendarWidget QSpinBox {{
                background-color: {input_bg};
                color: {text};
                border: 1px solid {border_rgba};
                border-radius: 4px;
            }}
            /* Navigation bar */
            QCalendarWidget QWidget#qt_calendar_navigationbar {{
                background-color: {card};
                border-top-left-radius: 8px;
                border-top-right-radius: 8px;
            }}
            /* Day grid */
            QCalendarWidget QAbstractItemView:enabled {{
                background-color: {sidebar};
                color: {text};
                selection-background-color: {accent};
                selection-color: {sidebar};
                outline: none;
            }}
            QCalendarWidget QAbstractItemView:disabled {{
                color: {muted};
            }}
            /* The weekday names and week numbers are plain items (the headers
               are hidden), so the theme's generic QTableView::item padding and
               min-height applied to every day cell and squeezed the label area
               until Qt elided "30" and "lun." to "...". Reset it here. */
            QCalendarWidget QAbstractItemView::item {{
                padding: 0px;
                margin: 0px;
                min-width: 0px;
                min-height: 0px;
                text-transform: none;
            }}

            /* Scrollbars */
            QScrollBar:vertical {{
                background-color: {sidebar};
                width: 6px;
                margin: 0px;
            }}
            QScrollBar::handle:vertical {{
                background-color: {border_rgba};
                min-height: 20px;
                border-radius: 3px;
            }}
            QScrollBar::handle:vertical:hover {{
                background-color: {accent};
            }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
                border: none;
                background: none;
                height: 0px;
            }}
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
                background: none;
            }}
        """

    def apply_legacy_polish(self) -> bool:
        """Apply fpdb-specific styling that qt_material does not cover reliably."""
        try:
            from PySide6.QtCore import Qt
            from PySide6.QtWidgets import QAbstractItemView, QApplication, QScrollArea

            app = QApplication.instance()
            if not app:
                log.warning("No QApplication instance found for legacy theme polish")
                return False

            app.setStyleSheet(self._scaled_base_stylesheet(app) + "\n" + self.build_legacy_app_stylesheet())
            app.setProperty("fpdb_applied_stylesheet", app.styleSheet())
            app.setProperty("fpdb_qt_material_theme", self._qt_material_theme)

            colors = self.get_legacy_palette()
            theme_colors = self.get_theme_colors()
            filter_stylesheet = self.build_filter_stylesheet()

            widgets = []
            try:
                widgets = list(app.allWidgets())
            except Exception:  # intentional broad catch: allWidgets might be a Mock in tests
                log.debug("Unable to enumerate widgets during theme refresh", exc_info=True)

            for widget in widgets:
                if isinstance(widget, QScrollArea) and widget.widget().__class__.__name__ == "Filters":
                    widget.setObjectName("filterSidebar")
                if widget.__class__.__name__ == "Filters":
                    widget.setStyleSheet(filter_stylesheet)
                    footer = getattr(widget, "_footer", None)  # the Apply/Reset footer is a sibling, not a child
                    if footer is not None:
                        footer.setStyleSheet(filter_stylesheet)
                    widget.update()
                if isinstance(widget, QAbstractItemView):
                    widget.setAlternatingRowColors(True)
                    widget.setStyleSheet("")
                    if hasattr(widget, "setShowGrid"):
                        widget.setShowGrid(True)
                    header = getattr(widget, "horizontalHeader", lambda: None)()
                    if header:
                        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
                if hasattr(widget, "colors") and isinstance(getattr(widget, "colors"), dict):
                    widget.colors.update(theme_colors)
                if hasattr(widget, "graphFrame") and hasattr(widget.graphFrame, "setStyleSheet"):
                    # Named only: the surface rules above paint the pane, so that the bar
                    # on it keeps its own ground (#1124).
                    widget.graphFrame.setObjectName("graphSurface")
                if hasattr(widget, "graphBox") and hasattr(widget.graphBox, "setStyleSheet"):
                    widget.graphBox.setObjectName("graphCanvasPanel")
                if hasattr(widget, "stats_frame") and hasattr(widget.stats_frame, "setObjectName"):
                    widget.stats_frame.setObjectName("statsSurface")
                if hasattr(widget, "handsFrame") and hasattr(widget.handsFrame, "setObjectName"):
                    widget.handsFrame.setObjectName("handsSurface")
                if hasattr(widget, "statsInfoFrame") and hasattr(widget.statsInfoFrame, "setObjectName"):
                    widget.statsInfoFrame.setObjectName("statsSurface")
                refresh_theme = getattr(widget, "refresh_theme", None)
                if callable(refresh_theme):
                    refresh_theme(colors, theme_colors)

            for widget in widgets:
                try:
                    widget.style().unpolish(widget)
                    widget.style().polish(widget)
                    widget.update()
                except Exception:  # intentional broad catch: style method might be mocked in tests
                    log.debug("Unable to repolish widget %r", widget, exc_info=True)
            app.processEvents()
            return True
        except (ImportError, RuntimeError, AttributeError) as e:
            log.warning(f"Error applying legacy theme polish: {e}")
            return False

    def _scaled_base_stylesheet(self, app) -> str:
        """qt_material's stylesheet at the text size, scaled from its own unscaled text (#946).

        The application stylesheet is our last output while it is unchanged: its
        base is then the one kept beside it, never the scaled one, so polishing
        again or changing the size does not compound. A theme just applied by
        qt_material is a new base.
        """
        from fpdb_3_legacy import text_scale

        current = app.styleSheet()
        current = current if isinstance(current, str) else ""
        kept = app.property("fpdb_unscaled_base_stylesheet")
        if current == app.property("fpdb_applied_stylesheet") and isinstance(kept, str):
            base = kept
        else:
            base = self._strip_legacy_polish(current)
        app.setProperty("fpdb_unscaled_base_stylesheet", base)
        return text_scale.scale_css(base)

    @staticmethod
    def _strip_legacy_polish(stylesheet: str) -> str:
        """Remove the previous fpdb polish block before appending a fresh one."""
        if not isinstance(stylesheet, str):
            return ""
        pattern = rf"{re.escape(FPDB_THEME_START)}.*?{re.escape(FPDB_THEME_END)}"
        return re.sub(pattern, "", stylesheet, flags=re.DOTALL)

    def initialize(self, config=None, main_window=None):
        """Initialize the ThemeManager.

        Args:
            config: Configuration instance
            main_window: Main window instance
        """
        with self._lock:
            if self.initialized:
                log.warning("ThemeManager already initialized")
                return

            self._config = config
            self._main_window = main_window

            # Load saved themes
            self._load_saved_themes()

            self.initialized = True
            log.info("ThemeManager initialized")

    def _load_saved_themes(self):
        """Load saved themes from configuration."""
        if not self._config:
            return

        try:
            # Load from XML configuration
            general = getattr(self._config, "general", {})

            if hasattr(self._config, "get_text_scale"):
                self._text_scale = self._config.get_text_scale()
            if hasattr(self._config, "get_filter_density"):
                self._filter_density = self._config.get_filter_density()

            saved_qt_theme = general.get("qt_material_theme", "dark_purple.xml")
            saved_popup_theme = general.get("popup_theme", "material_dark")

            # Validate themes
            if saved_qt_theme in (self.AVAILABLE_QT_THEMES or []):
                self._qt_material_theme = saved_qt_theme
            else:
                log.warning(f"Invalid qt_material theme: {saved_qt_theme}, using default")

            if saved_popup_theme in ["material_dark", "material_light", "classic"]:
                self._popup_theme = saved_popup_theme
            else:
                log.warning(f"Invalid popup theme: {saved_popup_theme}, using default")

            log.info(f"Loaded themes: qt={self._qt_material_theme}, popup={self._popup_theme}")

        except (AttributeError, TypeError, ValueError) as e:
            log.exception(f"Error loading saved themes: {e}")

    def apply_saved_theme(self) -> bool:
        """Show the theme saved in the configuration, if it is not already showing.

        For a process that follows the theme rather than owns it: the HUD is a
        subprocess of fpdb, so the configuration is how a theme chosen there
        reaches it. Nothing is saved here, because this process holding an older
        copy of the file must not write it back over the player's choice.

        A theme that is invalid or fails to apply leaves the current one on
        screen, or the default if nothing is showing yet.

        Returns:
            bool: True if the theme on screen changed.
        """
        with self._lock:
            # A custom theme created in fpdb since the last look needs a rescan.
            ThemeManager.AVAILABLE_QT_THEMES = self._detect_available_themes()
            self._load_saved_themes()

            wanted = self._qt_material_theme
            if wanted == self._applied_qt_theme:
                return False
            if self._try_apply_theme(wanted):
                self._applied_qt_theme = wanted
                return True

            self._qt_material_theme = self._applied_qt_theme or DEFAULT_QT_THEME
            if self._applied_qt_theme is None and wanted != DEFAULT_QT_THEME:
                log.warning("Theme %s could not be applied, using %s", wanted, DEFAULT_QT_THEME)
                if self._try_apply_theme(DEFAULT_QT_THEME):
                    self._applied_qt_theme = DEFAULT_QT_THEME
                    return True
            return False

    def _try_apply_theme(self, theme_name: str) -> bool:
        """Apply a theme, turning any failure into False.

        A custom theme only has its root element validated, so qt_material can
        raise anything while rendering it, and that must not stop the HUD.
        """
        try:
            return self._apply_theme_to_application(theme_name)
        except Exception:  # intentional broad catch: see the docstring.
            log.exception("Error applying theme %s", theme_name)
            return False

    def _detect_available_themes(self) -> list[str]:
        """Detect all available qt_material themes dynamically.

        Returns:
            list[str]: List of available theme names (including custom themes)
        """
        try:
            # Get built-in qt_material themes
            builtin_themes = self._get_builtin_qt_themes()

            # Themes shipped with fpdb (#950), then the user's own
            bundled_themes = self._get_bundled_themes()
            custom_themes = self._get_custom_themes()

            # Combine and sort: a user's theme may share a shipped theme's name
            return sorted(set(builtin_themes + bundled_themes + custom_themes))

        except (ImportError, OSError, AttributeError, TypeError) as e:
            log.exception(f"Error in theme detection: {e}")
            return self._get_fallback_themes()

    def _get_builtin_qt_themes(self) -> list[str]:
        """Get built-in qt_material themes.

        Returns:
            list[str]: List of built-in theme names
        """
        try:
            from PySide6.QtWidgets import QApplication

            # Ensure QApplication exists (required for qt_material)
            if QApplication.instance() is None:
                QApplication([])

            import qt_material

            available_themes = qt_material.list_themes()
            log.info(f"Detected {len(available_themes)} built-in qt_material themes")
            return available_themes

        except ImportError:
            log.warning("qt_material not available, using fallback theme list")
            return self._get_fallback_themes()
        except (RuntimeError, OSError, AttributeError) as e:
            log.warning(f"Error detecting qt_material themes: {e}, using fallback")
            return self._get_fallback_themes()

    def _get_bundled_themes(self) -> list[str]:
        """The themes shipped in ``fpdb_3_legacy/themes`` (#950)."""
        if not BUNDLED_THEMES_DIR.is_dir():
            return []
        return sorted(path.name for path in BUNDLED_THEMES_DIR.glob("*.xml") if self._validate_custom_theme(path))

    def is_bundled_theme(self, theme_name: str) -> bool:
        """Whether ``theme_name`` is shipped with fpdb (and not a user's theme of that name)."""
        return not self.is_custom_theme(theme_name) and (BUNDLED_THEMES_DIR / theme_name).is_file()

    def _get_custom_themes(self) -> list[str]:
        """Get custom themes from user directory.

        Returns:
            list[str]: List of custom theme names
        """
        custom_themes: list[str] = []

        try:
            if not CUSTOM_THEMES_DIR.exists():
                # Create custom themes directory if it doesn't exist
                CUSTOM_THEMES_DIR.mkdir(parents=True, exist_ok=True)
                log.info(f"Created custom themes directory: {CUSTOM_THEMES_DIR}")
                return custom_themes

            # Scan for .xml files in custom themes directory
            for theme_file in CUSTOM_THEMES_DIR.glob("*.xml"):
                if self._validate_custom_theme(theme_file):
                    custom_themes.append(theme_file.name)
                    log.debug(f"Found valid custom theme: {theme_file.name}")
                else:
                    log.warning(f"Invalid custom theme file: {theme_file.name}")

            if custom_themes:
                log.info(f"Detected {len(custom_themes)} custom themes")

        except OSError as e:
            log.exception(f"Error scanning custom themes: {e}")

        return custom_themes

    def _validate_custom_theme(self, theme_file: Path) -> bool:
        """Validate a custom theme file.

        Args:
            theme_file: Path to theme file

        Returns:
            bool: True if valid
        """
        try:
            # Basic validation - check if it's a valid XML file
            if not theme_file.is_file():
                log.info(f"Theme file does not exist: {theme_file}")
                return False

            if theme_file.suffix.lower() != ".xml":
                log.info(f"Theme file is not .xml: {theme_file}")
                return False

            with open(theme_file, encoding="utf-8") as f:
                content = f.read()

            # Check if file has content
            if not content.strip():
                log.info(f"Theme file is empty: {theme_file}")
                return False

            # Attempt to parse XML
            root = ET.fromstring(content)
            log.info(f"Successfully parsed XML for {theme_file}, root element: {root.tag}")

            # Check if it's a qt_material format theme (resources element) or our old format (theme element)
            if root.tag not in ["resources", "theme"]:
                log.info(f"Invalid root element {root.tag}, expected 'resources' or 'theme'")
                return False

            # Additional validation could be added here
            # (e.g., check for required color elements in qt_material format)

            return True

        except (OSError, UnicodeDecodeError, ET.ParseError, DefusedXmlException) as e:
            log.info(f"Custom theme validation failed for {theme_file}: {e}")
            log.info(
                f"Theme file content preview: {content[:200] if 'content' in locals() else 'Could not read content'}"
            )
            return False

    def _get_fallback_themes(self) -> list[str]:
        """Return fallback theme list if qt_material detection fails.

        Returns:
            list[str]: Fallback theme list
        """
        return [
            "dark_purple.xml",
            "dark_amber.xml",
            "dark_blue.xml",
            "dark_cyan.xml",
            "dark_lightgreen.xml",
            "dark_pink.xml",
            "dark_red.xml",
            "dark_teal.xml",
            "dark_yellow.xml",
            "light_amber.xml",
            "light_blue.xml",
            "light_cyan.xml",
            "light_lightgreen.xml",
            "light_pink.xml",
            "light_purple.xml",
            "light_red.xml",
            "light_teal.xml",
            "light_yellow.xml",
        ]

    def get_qt_material_theme(self) -> str:
        """Return the current qt_material theme."""
        return self._qt_material_theme

    def get_text_scale(self) -> float:
        """The saved application text size (#946)."""
        return self._text_scale

    def get_filter_density(self) -> str:
        """The filter sidebar density (#951): compact, standard or comfortable."""
        return self._filter_density

    def set_filter_density(self, density: str, save: bool = True) -> bool:
        """Show the filter sidebars at ``density`` now and remember it."""
        if normalize_density(density) != density:
            log.warning("Unsupported filter density: %s", density)
            return False
        self._filter_density = density
        _restyle_filters()
        config = self._config
        if save and config is not None and hasattr(config, "set_filter_density"):
            try:
                config.set_filter_density(density)
            except (OSError, ValueError):
                log.exception("Could not save the filter density")
                return False
        return True

    def apply_text_scale(self) -> float:
        """Put the saved text size on the application, before its theme is applied.

        Only the main window calls it: the HUD process never does, so HUD text
        keeps its own size setting (#764).
        """
        from fpdb_3_legacy import text_scale

        return text_scale.apply(self._text_scale)

    def set_text_scale(self, scale: float, save: bool = True) -> bool:
        """Show the application at text size ``scale`` and remember it."""
        from fpdb_3_legacy import text_scale

        if scale not in text_scale.TEXT_SCALES:
            log.warning("Unsupported text size: %s", scale)
            return False
        self._text_scale = text_scale.apply(scale)
        self.apply_legacy_polish()
        config = self._config
        if save and config is not None and hasattr(config, "set_text_scale"):
            try:
                config.set_text_scale(self._text_scale)
            except (OSError, ValueError):
                log.exception("Could not save the text size")
                return False
        return True

    def get_popup_theme(self) -> str:
        """Return the current popup theme."""
        return self._popup_theme

    def set_qt_material_theme(self, theme_name: str, save: bool = True, apply_to_ui: bool = True) -> bool:
        """Set the qt_material theme.

        Args:
            theme_name: qt_material theme name
            save: If True, save to configuration
            apply_to_ui: If True, apply theme to UI (avoid for UI-initiated changes)

        Returns:
            bool: True if successful
        """
        if theme_name not in (self.AVAILABLE_QT_THEMES or []):
            log.error(f"Unknown qt_material theme: {theme_name}")
            return False

        try:
            old_theme = self._qt_material_theme
            self._qt_material_theme = theme_name

            # Auto-sync popup theme based on mapping
            auto_popup_theme = self.QT_TO_POPUP_MAPPING.get(theme_name, "material_dark")
            self._popup_theme = auto_popup_theme

            # Apply theme to application (only if not called from UI)
            if apply_to_ui:
                if self._main_window and hasattr(self._main_window, "change_theme"):
                    try:
                        self._main_window.change_theme(theme_name)
                        log.info(f"Called main_window.change_theme({theme_name})")
                    except (RuntimeError, AttributeError, TypeError) as e:
                        log.warning(f"Error calling main_window.change_theme: {e}")
                        self._apply_theme_to_application(theme_name)
                else:
                    self._apply_theme_to_application(theme_name)

            # Save if requested
            if save:
                self._save_themes()

            log.info(f"Theme changed: {old_theme} -> {theme_name} (popup: {auto_popup_theme})")
            return True

        except Exception as e:  # intentional broad catch: theme callbacks and persistence are runtime-dependent.
            log.exception(f"Error setting qt_material theme: {e}")
            return False

    def set_popup_theme(self, theme_name: str, save: bool = True) -> bool:
        """Set the popup theme only.

        Args:
            theme_name: Popup theme name
            save: If True, save to configuration

        Returns:
            bool: True if successful
        """
        if theme_name not in ["material_dark", "material_light", "classic"]:
            log.error(f"Unknown popup theme: {theme_name}")
            return False

        try:
            old_theme = self._popup_theme
            self._popup_theme = theme_name

            # Save if requested
            if save:
                self._save_themes()

            log.info(f"Popup theme changed: {old_theme} -> {theme_name}")
            return True

        except (AttributeError, TypeError, OSError) as e:
            log.exception(f"Error setting popup theme: {e}")
            return False

    def set_global_theme(self, qt_theme: str, popup_theme: str | None = None, apply_to_ui: bool = True) -> bool:
        """Set a global theme (qt_material + popup).

        Args:
            qt_theme: qt_material theme
            popup_theme: Popup theme (optional, auto-determined if None)
            apply_to_ui: If True, apply theme to UI

        Returns:
            bool: True if successful
        """
        if popup_theme is None:
            popup_theme = self.QT_TO_POPUP_MAPPING.get(qt_theme, "material_dark")

        # Apply both themes without saving individually
        qt_success = self.set_qt_material_theme(qt_theme, save=False, apply_to_ui=apply_to_ui)
        popup_success = self.set_popup_theme(popup_theme, save=False)

        if qt_success and popup_success:
            # Save only once
            self._save_themes()
            return True

        return False

    def _save_themes(self):
        """Save themes to configuration."""
        if not self._config:
            log.warning("No config available for saving themes")
            return

        try:
            # This object may be older than the file: fpdb's dialogs save through
            # configs of their own, and saving writes the whole document back.
            if hasattr(self._config, "reload") and self._config.reload() is False:
                log.warning("Theme not saved: the configuration file could not be read")
                return

            # Save to general configuration dictionary
            if not hasattr(self._config, "general"):
                self._config.general = {}

            self._config.general["qt_material_theme"] = self._qt_material_theme
            self._config.general["popup_theme"] = self._popup_theme

            # Update XML DOM structure for persistence
            if hasattr(self._config, "doc") and self._config.doc:
                self._update_xml_theme_attributes()

            # Save configuration file
            if hasattr(self._config, "save"):
                self._config.save()
                log.info("Themes saved to configuration")
            else:
                log.warning("Config.save() method not available")

        except (AttributeError, TypeError, OSError) as e:
            log.exception(f"Error saving themes: {e}")

    def _update_xml_theme_attributes(self):
        """Update XML DOM with theme attributes."""
        try:
            if self._config is None or not getattr(self._config, "doc", None):
                return
            # Find the general element in the XML DOM
            general_nodes = self._config.doc.getElementsByTagName("general")

            if general_nodes:
                general_node = general_nodes[0]
                # Set theme attributes in XML DOM
                general_node.setAttribute("qt_material_theme", self._qt_material_theme)
                general_node.setAttribute("popup_theme", self._popup_theme)
                log.debug(
                    f"Updated XML general node with themes: qt={self._qt_material_theme}, popup={self._popup_theme}"
                )
            else:
                log.warning("No general element found in XML DOM")

        except (AttributeError, IndexError, TypeError) as e:
            log.exception(f"Error updating XML theme attributes: {e}")

    def get_available_qt_themes(self) -> list[str]:
        """Return the list of available qt_material themes."""
        return (self.AVAILABLE_QT_THEMES or []).copy()

    def get_available_popup_themes(self) -> list[str]:
        """Return the list of available popup themes."""
        return ["material_dark", "material_light", "classic"]

    def reset_to_defaults(self) -> bool:
        """Reset to default themes.

        Returns:
            bool: True if successful
        """
        return self.set_global_theme("dark_purple.xml", "material_dark")

    def install_custom_theme(self, theme_file_path: str, theme_name: str | None = None) -> bool:
        """Install a custom theme from file.

        Args:
            theme_file_path: Path to the theme file to install
            theme_name: Optional custom name (defaults to filename)

        Returns:
            bool: True if successfully installed
        """
        try:
            source_path = Path(theme_file_path)

            if not source_path.exists():
                log.error(f"Theme file not found: {theme_file_path}")
                return False

            # Validate the theme file
            if not self._validate_custom_theme(source_path):
                log.error(f"Invalid theme file: {theme_file_path}")
                return False

            # Determine destination filename
            if theme_name:
                if not theme_name.endswith(".xml"):
                    theme_name += ".xml"
                dest_filename = theme_name
            else:
                dest_filename = source_path.name

            # Ensure custom themes directory exists
            CUSTOM_THEMES_DIR.mkdir(parents=True, exist_ok=True)

            # Copy theme file to custom themes directory
            dest_path = CUSTOM_THEMES_DIR / dest_filename

            import shutil

            shutil.copy2(source_path, dest_path)

            # Refresh available themes list
            ThemeManager.AVAILABLE_QT_THEMES = self._detect_available_themes()

            log.info(f"Custom theme installed: {dest_filename}")
            return True

        except (OSError, UnicodeDecodeError, ET.ParseError, ImportError, DefusedXmlException) as e:
            log.exception(f"Error installing custom theme: {e}")
            return False

    def remove_custom_theme(self, theme_name: str) -> bool:
        """Remove a custom theme.

        Args:
            theme_name: Name of the custom theme to remove

        Returns:
            bool: True if successfully removed
        """
        try:
            theme_path = CUSTOM_THEMES_DIR / theme_name

            if not theme_path.exists():
                log.error(f"Custom theme not found: {theme_name}")
                return False

            # Don't allow removing if it's the current theme
            if self._qt_material_theme == theme_name:
                log.error(f"Cannot remove currently active theme: {theme_name}")
                return False

            # Remove the file
            theme_path.unlink()

            # Refresh available themes list
            ThemeManager.AVAILABLE_QT_THEMES = self._detect_available_themes()

            log.info(f"Custom theme removed: {theme_name}")
            return True

        except OSError as e:
            log.exception(f"Error removing custom theme: {e}")
            return False

    def list_custom_themes(self) -> list[str]:
        """List all installed custom themes.

        Returns:
            list[str]: List of custom theme names
        """
        return self._get_custom_themes()

    def is_custom_theme(self, theme_name: str) -> bool:
        """Check if a theme is a custom theme.

        Args:
            theme_name: Theme name to check

        Returns:
            bool: True if it's a custom theme
        """
        return theme_name in self._get_custom_themes()

    def get_custom_themes_directory(self) -> Path:
        """Get the custom themes directory path.

        Returns:
            Path: Path to custom themes directory
        """
        return CUSTOM_THEMES_DIR

    def _apply_theme_to_application(self, theme_name: str) -> bool:
        """Apply theme to the application, handling both built-in and custom themes.

        Args:
            theme_name: Theme name to apply

        Returns:
            bool: True if successfully applied
        """
        try:
            from PySide6.QtWidgets import QApplication

            if self.is_custom_theme(theme_name) or self.is_bundled_theme(theme_name):
                # Custom themes live in the user directory, fpdb's own in its
                # package (#950); both are handed to qt_material as an absolute
                # path: it loads any existing file directly, so we never write
                # inside its package directory (read-only in frozen/translocated
                # bundles).
                directory = CUSTOM_THEMES_DIR if self.is_custom_theme(theme_name) else BUNDLED_THEMES_DIR
                theme_path = directory / theme_name

                app = QApplication.instance()
                if not app:
                    log.warning("No QApplication instance found")
                    return False

                if not theme_path.is_file():
                    log.error(f"Custom theme file not found: {theme_path}")
                    return False

                try:
                    import qt_material

                    qt_material.apply_stylesheet(app, theme=str(theme_path))
                    self.apply_legacy_polish()
                    log.info(f"Applied custom theme via qt_material: {theme_name}")
                except (ImportError, OSError, RuntimeError, AttributeError) as e:
                    log.error(f"Error applying custom theme {theme_name}: {e}")
                    return False
            else:
                # For built-in themes, use qt_material directly
                app = QApplication.instance()
                if not app:
                    log.warning("No QApplication instance found")
                    return False

                try:
                    import qt_material

                    qt_material.apply_stylesheet(app, theme=theme_name)
                    self.apply_legacy_polish()
                    log.info(f"Applied built-in theme: {theme_name}")
                except (ImportError, RuntimeError, AttributeError) as e:
                    log.error(f"Error applying built-in theme {theme_name}: {e}")
                    return False

            return True

        except (ImportError, OSError, RuntimeError, AttributeError) as e:
            log.exception(f"Error applying theme to application: {e}")
            return False


def _restyle_filters() -> None:
    """Re-apply the filter stylesheet and spacing to every open filter sidebar."""
    from PySide6.QtWidgets import QApplication

    from fpdb_3_legacy.Filters import Filters

    for widget in QApplication.allWidgets():
        if isinstance(widget, Filters):
            widget.apply_density()
            continue
        report_layout = getattr(widget, "report_layout", None)
        refresh_report_spacing = getattr(report_layout, "refresh_density_spacing", None)
        if callable(refresh_report_spacing):
            refresh_report_spacing()
