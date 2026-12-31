"""Fallback messages remain legible on dark palettes."""

import pytest
from PySide6.QtGui import QColor, QPalette

from fpdb_3_legacy.chip_flows import AggregateEdge, FlowEdge
from fpdb_3_legacy.GuiChipFlows import FlowChord

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


@pytest.mark.parametrize("dense", [False, True])
def test_fallback_uses_palette_text(qtbot, dense):
    chord = FlowChord()
    qtbot.addWidget(chord)
    palette = chord.palette()
    palette.setColor(QPalette.ColorRole.Window, QColor("#202020"))
    palette.setColor(QPalette.ColorRole.Text, QColor("#ffffff"))
    chord.setPalette(palette)
    chord.setAutoFillBackground(True)
    if dense:
        chord.set_edges(tuple(AggregateEdge(FlowEdge(i, i + 1, 1, "net"), (i,))
                              for i in range(1, 12)), {})
    chord.resize(400, 300)
    chord.show()
    image = chord.grab().toImage()
    bright = sum(image.pixelColor(x, y).lightness() > 160
                 for y in range(110, 190) for x in range(40, 360))
    assert bright > 50
