"""Review controls remain fully visible beside a narrow tournament table."""

import pytest
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QScrollArea

from tests.qt.test_tour_hand_viewer_annotations import viewer

__all__ = ["viewer"]

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


@pytest.mark.parametrize("width,height", [(960, 1040), (768, 620), (683, 620), (640, 620)])
def test_quick_filter_controls_fit_the_visible_scroll_height(qtbot, viewer, width, height):
    viewer.resize(width, height)
    viewer.show()
    qtbot.wait(50)
    scroll = viewer.findChild(QScrollArea, "tourHandViewerQuickFilters")
    assert scroll is not None
    viewport = scroll.viewport()
    for control in [*viewer.review_bar.buttons.values(), viewer.flag_tags, viewer.row_tags]:
        assert control.width() <= viewport.width(), (control.objectName(), control.width(), viewport.width())
        scroll.ensureWidgetVisible(control, 0, 0)
        qtbot.wait(10)
        left = control.mapTo(viewport, QPoint(0, 0)).x()
        assert 0 <= left and left + control.width() <= viewport.width()
    for control in [*viewer.review_bar.buttons.values(), viewer.flag_tags, viewer.row_tags]:
        top = control.mapTo(viewport, QPoint(0, 0)).y()
        bottom = top + control.height()
        assert 0 <= top and bottom <= viewport.height(), (control.objectName(), top, bottom, viewport.height())
    if scroll.horizontalScrollBar().maximum() > 0:
        scroll.horizontalScrollBar().setValue(scroll.horizontalScrollBar().maximum())
        qtbot.wait(20)
        right = viewer.row_tags.mapTo(viewport, QPoint(viewer.row_tags.width(), 0)).x()
        assert right <= viewport.width()
