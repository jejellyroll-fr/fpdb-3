"""Undo a theme switch: the application state a Qt test leaves behind (#951, #1086).

``qt_material`` writes the application's stylesheet, palette, style, font and the
three properties fpdb keeps beside them, and nothing in a theme change puts back
what the previous theme replaced. A test that switches theme therefore tints
every file that runs after it: the padding of the installed stylesheet grows the
minimum size of every later widget, so a window measured against a 1024x640
laptop no longer fits (645px needed, ``ModernHudPreferences`` demanding 1160px
where it used to demand 1024), and the failure lands in a file that never touched
the theme.

Both leaks found so far came from this: ``test_report_matrix.py``'s both-themes
test, and ``test_filter_sidebar_sticky.py``'s detached-footer restyle. Wrap the
switch instead of teaching each measuring test to tolerate the tint.

Same restore pattern as the ``themed`` fixture of ``tests/qt/test_text_scale_app.py``,
with a ``finally`` so a failure in the middle does not leave the application
tinted either.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator

from PySide6.QtWidgets import QApplication

#: The application properties a theme switch writes, and that a later test inherits.
THEMED_PROPERTIES = ("fpdb_applied_stylesheet", "fpdb_unscaled_base_stylesheet", "fpdb_qt_material_theme")


def application() -> QApplication:
    """The running application, created on first use (Qt aborts without one)."""
    return QApplication.instance() or QApplication([])


@contextlib.contextmanager
def application_state() -> Iterator[None]:
    """Put the application back as it was found, whatever the block did to it."""
    app = application()
    stylesheet = app.styleSheet()
    palette = app.palette()
    font = app.font()
    style = app.style()
    properties = {name: app.property(name) for name in THEMED_PROPERTIES}
    try:
        yield
    finally:
        # Stylesheet first: setStyle repolishes every live widget with what is installed.
        app.setStyleSheet(stylesheet if isinstance(stylesheet, str) else "")
        app.setPalette(palette)
        app.setFont(font)
        if style is not None:
            app.setStyle(style)
        for name, value in properties.items():
            app.setProperty(name, value)
        app.processEvents()
