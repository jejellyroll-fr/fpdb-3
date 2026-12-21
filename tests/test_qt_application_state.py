"""The Qt state guard restores values without reusing deleted style wrappers."""

from __future__ import annotations

import pytest
import shiboken6
from PySide6.QtGui import QFont, QPalette
from PySide6.QtWidgets import QApplication, QLabel, QProxyStyle, QStyle, QStyleFactory

from tests.helpers.qt_application_state import THEMED_PROPERTIES, application_state

pytestmark = pytest.mark.qt


def _property_names(app: QApplication) -> set[str]:
    return {bytes(name).decode("utf-8") for name in app.dynamicPropertyNames()}


def _different_style_key(app: QApplication) -> str:
    current = app.style().objectName().casefold()
    return next(key for key in QStyleFactory.keys() if key.casefold() != current)


def test_restores_a_replaced_factory_style_and_all_theme_values(qapp) -> None:
    app = qapp
    with application_state():
        # Other Qt tests can leave a stylesheet wrapper on the shared app.
        # Use a known factory style for the inner replacement assertion.
        original_key = next(iter(QStyleFactory.keys()))
        app.setStyleSheet("")
        app.setStyle(QStyleFactory.create(original_key))
        style_name = app.style().objectName()
        stylesheet = app.styleSheet()
        palette = app.palette()
        font = app.font()
        vertical_spacing = app.style().pixelMetric(QStyle.PixelMetric.PM_LayoutVerticalSpacing)
        property_names = _property_names(app)
        previous_properties = {name: app.property(name) for name in THEMED_PROPERTIES}

        with application_state():
            app.setStyle(QStyleFactory.create(_different_style_key(app)))
            app.setStyleSheet("QLabel { margin: 3px; }")
            app.setPalette(QPalette())
            app.setFont(QFont("monospace", 13))
            for name in THEMED_PROPERTIES:
                app.setProperty(name, f"changed:{name}")
            app.processEvents()

        assert app.style().objectName().casefold() == style_name.casefold()
        assert app.styleSheet() == stylesheet
        assert app.palette() == palette
        assert app.font() == font
        assert app.style().pixelMetric(QStyle.PixelMetric.PM_LayoutVerticalSpacing) == vertical_spacing
        assert _property_names(app) == property_names
        assert {name: app.property(name) for name in THEMED_PROPERTIES} == previous_properties
        widget = QLabel()
        assert widget.font() == font
        assert widget.palette() == palette
        widget.deleteLater()
        app.processEvents()


def test_restores_factory_style_when_stylesheet_wrapper_is_removed(qapp) -> None:
    app = qapp
    style_key = next(iter(QStyleFactory.keys()))
    with application_state():
        app.setStyleSheet("")
        app.setStyle(QStyleFactory.create(style_key))
        app.setStyleSheet("QLabel { margin: 3px; }")
        stylesheet = app.styleSheet()
        spacing = app.style().pixelMetric(QStyle.PixelMetric.PM_LayoutVerticalSpacing)

        with application_state():
            app.setStyleSheet("")

        assert app.styleSheet() == stylesheet
        assert app.style().pixelMetric(QStyle.PixelMetric.PM_LayoutVerticalSpacing) == spacing


def test_nested_state_contexts_restore_their_own_snapshots(qapp) -> None:
    app = qapp
    original = app.styleSheet()
    with application_state():
        app.setStyleSheet("QLabel { margin: 5px; }")
        outer = app.styleSheet()
        with application_state():
            app.setStyleSheet("QLabel { margin: 9px; }")
        assert app.styleSheet() == outer
    assert app.styleSheet() == original


def test_absent_dynamic_properties_remain_absent(qapp) -> None:
    app = qapp
    with application_state():
        for name in THEMED_PROPERTIES:
            app.setProperty(name, None)
        before = _property_names(app)
        with application_state():
            for name in THEMED_PROPERTIES:
                app.setProperty(name, "temporary")
        assert _property_names(app) == before
        assert not set(THEMED_PROPERTIES) & _property_names(app)


def test_exception_does_not_skip_restoration(qapp) -> None:
    app = qapp
    stylesheet = app.styleSheet()
    property_names = _property_names(app)

    with pytest.raises(ValueError, match="test failure"):
        with application_state():
            app.setStyleSheet("QLabel { margin: 11px; }")
            app.setProperty(THEMED_PROPERTIES[0], "temporary")
            raise ValueError("test failure")

    assert app.styleSheet() == stylesheet
    assert _property_names(app) == property_names


def test_deleted_original_proxy_style_fails_clearly_without_masking_body_error(qapp) -> None:
    app = qapp
    with application_state():
        original_key = next(iter(QStyleFactory.keys()))
        original_proxy = QProxyStyle(original_key)
        app.setStyle(original_proxy)
        proxy = app.style()
        replacement = QStyleFactory.create(_different_style_key(app))
        with pytest.raises(ValueError, match="body error") as caught:
            with application_state():
                app.setStyle(replacement)
                if shiboken6.isValid(proxy):
                    shiboken6.delete(proxy)
                raise ValueError("body error")
        assert any("custom Qt style" in note for note in caught.value.__notes__)


def test_deleted_original_proxy_style_fails_clearly_on_normal_exit(qapp) -> None:
    app = qapp
    with application_state():
        original_key = next(iter(QStyleFactory.keys()))
        app.setStyle(QProxyStyle(original_key))
        proxy = app.style()
        with pytest.raises(RuntimeError, match="original custom Qt style"):
            with application_state():
                app.setStyle(QStyleFactory.create(_different_style_key(app)))
                if shiboken6.isValid(proxy):
                    shiboken6.delete(proxy)
        assert app.style() is not proxy
