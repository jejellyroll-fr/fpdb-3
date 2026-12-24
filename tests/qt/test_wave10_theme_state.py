"""Theme switches must leave the singleton and Qt in their original state."""

import pytest

from fpdb_3_legacy.ThemeManager import ThemeManager
from tests.helpers.qt_application_state import application, application_state, switch_theme_like_the_app

pytestmark = pytest.mark.qt


def _theme_state():
    manager = ThemeManager()
    return manager.get_qt_material_theme(), manager.get_popup_theme(), manager._applied_qt_theme


@pytest.mark.parametrize("fail", [False, True])
def test_theme_switch_restores_manager_and_application(qtbot, fail):
    qtbot.wait(0)  # Ensure the Qt application is initialized before capturing its state.
    with application_state():
        before = _theme_state()
        stylesheet = application().styleSheet()
        target = "light_blue.xml" if before[0] != "light_blue.xml" else "dark_teal.xml"

        def change_theme():
            with application_state():
                switch_theme_like_the_app(target)
                assert _theme_state()[0] == target
                if fail:
                    raise ValueError("test interruption")

        if fail:
            with pytest.raises(ValueError, match="test interruption"):
                change_theme()
        else:
            change_theme()
        assert _theme_state() == before
        assert application().styleSheet() == stylesheet
