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

import shiboken6
from PySide6.QtWidgets import QApplication, QProxyStyle, QStyle, QStyleFactory

#: The application properties a theme switch writes, and that a later test inherits.
THEMED_PROPERTIES = ("fpdb_applied_stylesheet", "fpdb_unscaled_base_stylesheet", "fpdb_qt_material_theme")


def application() -> QApplication:
    """The running application, created on first use (Qt aborts without one)."""
    return QApplication.instance() or QApplication([])


def _property_names(app: QApplication) -> set[str]:
    return {bytes(name).decode("utf-8") for name in app.dynamicPropertyNames()}


def _factory_key(style: QStyle) -> str | None:
    """Return a Qt factory key only for a built-in, non-proxy style."""
    if isinstance(style, QProxyStyle) or type(style).__module__ != "PySide6.QtWidgets":
        return None
    name = style.objectName()
    return next((key for key in QStyleFactory.keys() if key.casefold() == name.casefold()), None)


def _application_factory_key(app: QApplication, style: QStyle, stylesheet: str) -> str | None:
    """Find the built-in style below Qt's stylesheet wrapper, when present."""
    key = _factory_key(style)
    if key is not None or not stylesheet:
        return key
    app.setStyleSheet("")
    try:
        return _factory_key(app.style())
    finally:
        app.setStyleSheet(stylesheet)


def _restore_style(app: QApplication, style: QStyle, factory_key: str | None, style_name: str) -> None:
    if shiboken6.isValid(style):
        app.setStyle(style)
        return
    if factory_key is None:
        raise RuntimeError(
            f"Cannot restore the original custom Qt style {style_name!r}: "
            "its C++ object was deleted and it has no safe factory key",
        )
    restored = QStyleFactory.create(factory_key)
    if restored is None:
        raise RuntimeError(f"Qt could not recreate the original style {factory_key!r}")
    app.setStyle(restored)


def _restore(app: QApplication, stylesheet: str, palette, font, style: QStyle, factory_key, style_name, properties) -> None:
    # Stylesheet first: setStyle repolishes every live widget with what is installed.
    app.setStyleSheet(stylesheet)
    app.setPalette(palette)
    app.setFont(font)
    style_error = None
    try:
        _restore_style(app, style, factory_key, style_name)
    except RuntimeError as error:
        style_error = error
    for name, (was_present, value) in properties.items():
        app.setProperty(name, value if was_present else None)
    app.processEvents()
    if style_error is not None:
        raise style_error


@contextlib.contextmanager
def application_state() -> Iterator[None]:
    """Put the application back as it was found, whatever the block did to it."""
    from fpdb_3_legacy.ThemeManager import ThemeManager

    manager = ThemeManager()
    theme_state = (manager._qt_material_theme, manager._popup_theme, manager._applied_qt_theme)
    app = application()
    stylesheet = app.styleSheet() or ""
    palette = app.palette()
    font = app.font()
    style = app.style()
    style_name = style.objectName()
    factory_key = _application_factory_key(app, style, stylesheet)
    property_names = _property_names(app)
    properties = {name: (name in property_names, app.property(name)) for name in THEMED_PROPERTIES}
    try:
        yield
    except BaseException as original_error:
        try:
            _restore(app, stylesheet, palette, font, style, factory_key, style_name, properties)
        except Exception as restore_error:
            original_error.add_note(f"Qt application state restoration also failed: {restore_error}")
        raise
    else:
        _restore(app, stylesheet, palette, font, style, factory_key, style_name, properties)
    finally:
        manager._qt_material_theme, manager._popup_theme, manager._applied_qt_theme = theme_state


def switch_theme_like_the_app(target: str) -> None:
    """Replicate ``fpdb.pyw::change_theme``'s call sequence, without persistence.

    change_theme calls ``set_qt_material_theme(..., apply_to_ui=False)``, then
    ``_apply_theme_to_application``, then ``apply_legacy_polish`` -- which re-applies
    the application stylesheet and invokes ``refresh_theme(colors, theme_colors)`` on
    every live widget. The widgets themselves are never rebuilt. Call it inside
    :func:`application_state`, which undoes it.
    """
    from fpdb_3_legacy.ThemeManager import ThemeManager

    app = application()
    manager = ThemeManager()
    assert manager.set_qt_material_theme(target, save=False, apply_to_ui=False), f"could not set {target}"
    manager._apply_theme_to_application(target)
    assert manager.apply_legacy_polish(), "apply_legacy_polish failed"
    app.processEvents()
    app.processEvents()
