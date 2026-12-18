"""The replayer's push buttons read on the ground each button paints (#1151).

The replayer styles its transport, speed, street and action buttons in one
stylesheet (``GuiReplayer._apply_replayer_style``). The ink was taken from a
palette role without checking it against the button's own ground: the normal
button wrote ``accent_hover`` on ``panel``, and the active (``streetActive``)
button wrote ``text`` on ``accent_soft``. Measured off the declared pairs (the
colours the stylesheet resolves into each button's palette):

* ``light_blue`` normal button: ``accent_hover`` ``#6895e4`` on ``panel``
  ``#dddddd`` = **2.21:1** -- Start, Play, Next, End, the speed presets,
  History, Share, Solver review and the street buttons all failed (the audit
  counted 348 findings on this widget).
* ``dark_teal`` active button: ``text`` ``#eef3f7`` on ``accent_soft``
  ``#51bbab`` = **2.08:1** -- the highlighted street and the active speed
  preset (48 findings). White cannot read on that medium teal (best 2.32:1);
  only a dark ink reaches the floor there (black reaches 9.05:1).

The fix chooses each state's ink with
:func:`fpdb_3_legacy.color_contrast.readable_on` against that state's own
ground, so the ink keeps its hue where it already reads and moves toward black
or white only where it does not.

What is pinned here is the **declared** pair -- the ink and ground the
stylesheet resolves into each button's palette, read back off the widget -- not
rendered pixels. Rendered-pixel measurement is platform-dependent: on Ubuntu
the speed buttons rasterise as blends (a near-ground blend sampled as the ink,
reading 1.00:1), which is a measurement artefact, not a real ink, and it made
this test red on Ubuntu while macOS and Windows passed. So the pass/fail gate
below reads the declared pair (renderer-independent); the rendered-pixel ratio
is printed alongside purely as a diagnostic and never raises.

The disabled button rule (``muted_text`` on ``surface_panel``) already read in
both themes and is not touched. The separate ``ReplayInspector`` tile label is
a different widget and a different root cause; it is not covered here.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PySide6.QtCore import QRect
from PySide6.QtGui import QImage, QPalette
from PySide6.QtWidgets import QApplication, QPushButton, QStyle, QStyleOptionButton

from fpdb_3_legacy import color_contrast
from fpdb_3_legacy.GuiReplayer import GuiReplayer
from fpdb_3_legacy.ThemeManager import ThemeManager
from tests.helpers.qt_application_state import application_state

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "hands" / "pokerstars"
CASH_HAND = "holdem/cash_nl_6max.txt"

#: The two themes every visual review compares (#950): one dark, one light, both shipped.
THEMES = ("dark_teal.xml", "light_blue.xml")

#: What a button label at body size needs against the ground it sits on: WCAG 1.4.3.
CONTRAST_MIN = color_contrast.TEXT_MIN

#: A colour must cover this many pixels to count as ink rather than antialiasing.
#: Used only by the diagnostic rendered-pixel print, never by the gate.
INK_PIXELS = 6


def _hex(colour) -> str:
    """A QColor as a #rrggbb string, so color_contrast can read it."""
    return f"#{colour.red():02x}{colour.green():02x}{colour.blue():02x}"


def _declared_pair(button: QPushButton) -> tuple[str, str]:
    """The ink and ground the stylesheet declares for this button, read off its palette.

    Qt resolves the matching stylesheet rules (including the ``streetActive``
    attribute selector) into the widget's palette, so ``ButtonText`` is the declared
    label ink and ``Button`` the declared ground. This is renderer-independent --
    unlike rendered pixels, which rasterise differently on each platform.
    """
    palette = button.palette()
    return _hex(palette.color(QPalette.ColorRole.ButtonText)), _hex(palette.color(QPalette.ColorRole.Button))


def _text_rect(button: QPushButton) -> QRect:
    """Where the button draws its label: the push-button contents box, not the border."""
    option = QStyleOptionButton()
    button.initStyleOption(option)
    return button.style().subElementRect(QStyle.SubElement.SE_PushButtonContents, option, button)


def _rendered_ratio(button: QPushButton) -> tuple[str, str, float] | None:
    """Diagnostic only: the contrast the rendered pixels show. Never used to gate.

    Platform-dependent -- on Ubuntu the speed buttons rasterise as blends -- so this
    is printed for information and never asserted.
    """
    image = button.grab().toImage().convertToFormat(QImage.Format.Format_RGB32)
    rect = _text_rect(button).intersected(QRect(0, 0, image.width(), image.height()))
    if rect.width() < 2 or rect.height() < 2:
        return None
    region = image.copy(rect)
    pixels = [_hex(region.pixelColor(x, y)) for y in range(region.height()) for x in range(region.width())]
    counts = Counter(pixels)
    ground = counts.most_common(1)[0][0]
    best = None
    best_ratio = 0.0
    for colour, n in counts.items():
        if n < INK_PIXELS or colour == ground:
            continue
        ratio = color_contrast.contrast_ratio(colour, ground)
        if ratio > best_ratio:
            best_ratio = ratio
            best = (colour, ground, ratio)
    return best


def _visible_buttons(replayer: GuiReplayer) -> list[QPushButton]:
    """Every visible, enabled push button -- the population the audit measures."""
    return [button for button in replayer.findChildren(QPushButton) if button.isVisible() and button.isEnabled()]


@pytest.fixture
def themed():
    """The application on each bundled theme in turn, put back as it was found."""
    with application_state():
        yield ThemeManager()


@pytest.fixture
def make_replayer(qtbot, importer, fresh_db, legacy_config, tmp_path):
    """A real offscreen replayer on one imported hand, the way the other replay tests build it."""

    def build() -> GuiReplayer:
        source = FIXTURES / CASH_HAND
        copy = tmp_path / "cash_nl_6max.txt"
        copy.write_bytes(source.read_bytes())
        importer.addImportFile(str(copy), "PokerStars")
        importer.runImport()
        cursor = fresh_db.get_cursor()
        cursor.execute("SELECT MAX(id) FROM Hands")
        hand_id = int(cursor.fetchone()[0])
        widget = GuiReplayer(legacy_config, fresh_db.sql, MagicMock(), [hand_id], db=fresh_db)
        qtbot.addWidget(widget)
        widget.play_hand(0)
        widget.resize(1400, 900)
        widget.show()
        QApplication.processEvents()
        return widget

    yield build


@pytest.mark.parametrize("theme", THEMES)
def test_every_button_label_reads_on_its_own_ground(themed, make_replayer, theme) -> None:
    """The declared pair gate: each button's declared ink clears the floor on its declared ground.

    Read off each button's palette (renderer-independent). The rendered-pixel ratio is
    printed as a diagnostic only and never raises.
    """
    themed.set_qt_material_theme(theme, QApplication.instance())
    replayer = make_replayer()

    buttons = _visible_buttons(replayer)
    assert buttons, "no visible enabled buttons to measure"
    worst = None
    worst_ratio = float("inf")
    failures = []
    for button in buttons:
        ink, ground = _declared_pair(button)
        ratio = color_contrast.contrast_ratio(ink, ground)
        if ratio < worst_ratio:
            worst_ratio = ratio
            worst = (ink, ground, ratio, button.text())
        if ratio < CONTRAST_MIN:
            failures.append(f"{button.text()!r}: declared {ink} on {ground} = {ratio:.2f}:1")
        rendered = _rendered_ratio(button)
        if rendered is not None:
            print(
                f"  diagnostic {button.text()!r}: declared {ink} on {ground} = {ratio:.2f}:1; "
                f"rendered pixels {rendered[0]} on {rendered[1]} = {rendered[2]:.2f}:1"
            )

    assert not failures, f"{theme}: {len(failures)} button label(s) under the {CONTRAST_MIN}:1 floor: " + "; ".join(
        failures
    )
    assert worst is not None
    ink, ground, ratio, text = worst
    print(f"{theme}: worst declared button {text!r} ink {ink} on {ground} = {ratio:.2f}:1")


@pytest.mark.parametrize("theme", THEMES)
def test_the_declared_ink_matches_the_exposed_ink(themed, make_replayer, theme) -> None:
    """The palette-declared ink is the readable_on ink the fix exposes, and it reads on its ground.

    Renderer-independent consistency check: the stylesheet declares exactly the ink the
    fix computed (exposed on the replayer), and that ink clears the floor on the ground
    the stylesheet carries. On the unfixed base these attributes do not exist and the
    gate above fails with the issue's own ratios.
    """
    themed.set_qt_material_theme(theme, QApplication.instance())
    replayer = make_replayer()

    normal_ink = replayer._replayer_button_ink
    normal_ground = replayer._replayer_button_ground
    active_ink = replayer._replayer_button_active_ink
    active_ground = replayer._replayer_button_active_ground

    assert color_contrast.contrast_ratio(normal_ink, normal_ground) >= CONTRAST_MIN, (
        f"{theme}: the normal button ink {normal_ink} is under the {CONTRAST_MIN}:1 floor on its ground {normal_ground}"
    )
    assert color_contrast.contrast_ratio(active_ink, active_ground) >= CONTRAST_MIN, (
        f"{theme}: the active button ink {active_ink} is under the {CONTRAST_MIN}:1 floor on its ground {active_ground}"
    )

    normal = next(b for b in _visible_buttons(replayer) if not b.property("streetActive"))
    active = next(b for b in _visible_buttons(replayer) if b.property("streetActive"))
    assert _declared_pair(normal)[0] == normal_ink
    assert _declared_pair(normal)[1] == normal_ground
    assert _declared_pair(active)[0] == active_ink
    assert _declared_pair(active)[1] == active_ground


def test_the_two_bundled_themes_do_not_share_one_button_ink(themed, make_replayer) -> None:
    """The defect was a palette role that failed on one theme; the declared ink must follow the ground."""
    inks = {}
    for theme in THEMES:
        themed.set_qt_material_theme(theme, QApplication.instance())
        replayer = make_replayer()
        button = next(b for b in _visible_buttons(replayer) if b.text() == "Play")
        inks[theme] = _declared_pair(button)[0]
        replayer.close()

    assert inks["dark_teal.xml"] != inks["light_blue.xml"], inks
