"""The shared tag picker, icon renderer and tag row (#1083).

These are the contracts every surface now leans on: the bookmark dialog, the
Replayer's pane and the Hand Viewer's filter all build from the same widget, so
what is asserted here holds in all three places.
"""

from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint, QRect, QSize, Qt
from PySide6.QtGui import QColor, QFont
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QStyleOption, QStyleOptionToolButton, QWidget

from fpdb_3_legacy import color_contrast
from fpdb_3_legacy.hand_bookmark_filters import TAGS_ALL, TAGS_ANY
from fpdb_3_legacy.tag_icons import CONTROL_ICON_PX
from fpdb_3_legacy.tag_picker import ARROW_ROOM, MIN_CONTROL_WIDTH, popup_position
from fpdb_3_legacy.tag_presentation import TagVisual, visual
from fpdb_3_legacy.tag_widgets import (
    ASSIGN,
    FILTER,
    TagCatalogView,
    TagChipRow,
    TagPicker,
    tag_icon,
    tag_pixmap,
)
from tests.helpers.tag_visual_corpus import catalogue, dark_palette, light_palette

pytestmark = pytest.mark.qt

DARK = dark_palette()
LIGHT = light_palette()

CATALOGUE = catalogue()
FALLBACK_POINT_SIZE = 9.0


@pytest.fixture
def view(qtbot) -> TagCatalogView:
    widget = TagCatalogView(mode=ASSIGN)
    qtbot.addWidget(widget)
    widget.set_catalog(CATALOGUE, [1])
    return widget


@pytest.fixture
def picker(qtbot) -> TagPicker:
    widget = TagPicker(mode=ASSIGN, label="Tags")
    qtbot.addWidget(widget)
    widget.set_catalog(CATALOGUE, [])
    return widget


# -- the icon renderer ----------------------------------------------------


def test_an_icon_is_drawn_at_the_requested_size() -> None:
    assert tag_icon(visual(CATALOGUE[0]), size=16, ratio=1.0).availableSizes()[0].width() == 16


def test_an_icon_is_drawn_in_the_tag_accent() -> None:
    image = tag_pixmap(visual(CATALOGUE[0]), size=24, colors=LIGHT, ratio=1.0).toImage()

    drawn = {image.pixelColor(x, y).name() for x in range(24) for y in range(24) if image.pixelColor(x, y).alpha()}
    assert drawn, "an icon that draws nothing is not an icon"
    assert color_contrast.contrast_ratio("#dc2626", "#ffffff") >= color_contrast.GRAPHIC_MIN
    assert "#dc2626" in drawn or any(color_contrast.contrast_ratio(color, "#ffffff") >= 3.0 for color in drawn)


def test_an_icon_of_a_tag_without_an_accent_uses_the_theme_accent() -> None:
    image = tag_pixmap(visual(CATALOGUE[2]), size=24, colors=DARK, ratio=1.0).toImage()

    drawn = {image.pixelColor(x, y).name() for x in range(24) for y in range(24) if image.pixelColor(x, y).alpha()}
    assert drawn, "the generic path still draws"
    assert all(color_contrast.contrast_ratio(color, "#1b2026") >= 3.0 for color in drawn if color != "#000000")


def _drawn_pixels(shown: TagVisual) -> set[tuple[int, int]]:
    image = tag_pixmap(shown, size=24, colors=LIGHT, ratio=1.0).toImage()
    return {(x, y) for x in range(24) for y in range(24) if image.pixelColor(x, y).alpha()}


def test_every_bounded_icon_key_draws_its_own_shape() -> None:
    keys = ["tag", "circle-question", "warning", "thumbs-up", "book-open", "lightning", "speech-bubble"]
    drawn = {key: _drawn_pixels(TagVisual(id=1, name=key, icon=key, color="#7c3aed")) for key in keys}

    assert all(pixels for pixels in drawn.values()), "every key draws something"
    assert len({frozenset(pixels) for pixels in drawn.values()}) == len(keys), "no two keys share one shape"


def test_an_unknown_key_draws_the_generic_tag() -> None:
    unknown = tag_pixmap(TagVisual(id=1, name="x", icon="not-a-key"), size=16, colors=LIGHT, ratio=1.0)
    generic = tag_pixmap(TagVisual(id=1, name="x", icon="tag"), size=16, colors=LIGHT, ratio=1.0)

    assert unknown.toImage() == generic.toImage()


# -- the searchable catalogue ----------------------------------------------


def test_the_catalogue_lists_the_offered_tags_before_the_personal_ones(view: TagCatalogView) -> None:
    assert view.visible_names() == ["Mistake", "Bluff", "my note.key*"]


def test_each_row_carries_an_icon_and_names_itself_and_its_icon(view: TagCatalogView) -> None:
    items = [row for row in (view.model.item(i) for i in range(view.model.rowCount())) if row is not None]
    tags = [item for item in items if item.text() != "Default tags" and item.text() != "Your tags"]

    assert all(not item.icon().isNull() for item in tags)
    assert tags[0].data(Qt.ItemDataRole.AccessibleTextRole) == "Mistake, Warning"
    assert "Warning" in tags[0].data(Qt.ItemDataRole.ToolTipRole)
    assert tags[2].data(Qt.ItemDataRole.AccessibleTextRole) == "my note.key*, Note"


def test_the_assigned_tags_are_the_checked_ones(view: TagCatalogView) -> None:
    assert view.assigned() == (1,)
    assert view.clear_button.isEnabled()


def test_a_toggle_reports_the_tag_and_its_new_state(view: TagCatalogView) -> None:
    seen: list[tuple[int, bool]] = []
    view.tagToggled.connect(lambda tag_id, checked: seen.append((tag_id, checked)))
    changes: list[bool] = []
    view.assignedChanged.connect(lambda: changes.append(True))

    target = next(
        row for row in (view.model.item(i) for i in range(view.model.rowCount())) if row and row.text() == "Bluff"
    )
    target.setCheckState(Qt.CheckState.Checked)

    assert seen == [(2, True)]
    assert view.assigned() == (1, 2)
    assert changes, "the closed summary follows the toggle"
    target.setCheckState(Qt.CheckState.Unchecked)
    assert seen[-1] == (2, False)


def test_setting_the_assigned_ids_checks_them_without_announcing_a_toggle(view: TagCatalogView) -> None:
    seen: list[tuple[int, bool]] = []
    view.tagToggled.connect(lambda tag_id, checked: seen.append((tag_id, checked)))

    view.set_assigned([2, 3])

    assert view.assigned() == (2, 3)
    assert not seen, "a refresh is not something the person did"


def test_clearing_is_only_offered_when_the_hand_carries_a_tag(view: TagCatalogView) -> None:
    view.set_assigned([])

    assert not view.clear_button.isEnabled()
    view.set_assigned([3])
    assert view.clear_button.isEnabled()


def test_the_search_takes_what_is_typed_literally(view: TagCatalogView) -> None:
    view.search.setText(".")
    assert view.visible_names() == ["my note.key*"], "a dot matches a dot, never any character"

    view.search.setText("*")
    assert view.visible_names() == ["my note.key*"], "the star in a tag name is a star"

    view.search.setText("blu")
    assert view.visible_names() == ["Bluff"], "the search is case-insensitive"

    view.search.setText("river")
    assert view.visible_names() == ["my note.key*"], "a tag is found by its description too"


def test_a_group_header_stays_while_one_of_its_tags_matches(view: TagCatalogView) -> None:
    view.search.setText("bluff")

    shown = [view.proxy.index(r, 0).data(Qt.ItemDataRole.DisplayRole) for r in range(view.proxy.rowCount())]
    assert shown == ["Default tags", "Bluff"]


def test_an_empty_search_shows_the_whole_catalogue_again(view: TagCatalogView) -> None:
    view.search.setText("bluff")
    view.search.clear()

    assert view.visible_names() == ["Mistake", "Bluff", "my note.key*"]


def test_clear_manage_and_create_are_reported_not_performed(view: TagCatalogView) -> None:
    asked: list[str] = []
    view.clearRequested.connect(lambda: asked.append("clear"))
    view.manageRequested.connect(lambda: asked.append("manage"))
    view.createRequested.connect(asked.append)

    view.clear_button.click()
    view.manage_button.click()
    view.new_tag.setText("  a new one  ")
    view.add_button.click()

    assert asked == ["clear", "manage", "a new one"], "the view names what to do; the surface does it"


def test_an_empty_new_tag_name_is_not_reported(view: TagCatalogView) -> None:
    asked: list[str] = []
    view.createRequested.connect(asked.append)

    view.new_tag.setText("   ")
    view.add_button.click()

    assert not asked


def test_escape_clears_the_search_before_it_closes_the_list(view: TagCatalogView) -> None:
    closed: list[bool] = []
    view.dismiss = lambda: closed.append(True)  # type: ignore[method-assign]
    view.search.setText("bluff")

    QTest.keyClick(view.search, Qt.Key.Key_Escape)
    assert view.search.text() == "" and not closed

    QTest.keyClick(view.search, Qt.Key.Key_Escape)
    assert closed == [True], "the second Escape closes what holds the list"


def test_the_keyboard_reaches_the_list_from_the_search_field(view: TagCatalogView) -> None:
    view.show()

    QTest.keyClick(view.search, Qt.Key.Key_Down)

    assert view.focusWidget() is view.list
    current = view.list.currentIndex()
    assert current.isValid() and not current.data(Qt.ItemDataRole.DisplayRole).endswith("tags")


def test_the_filter_variant_offers_any_all_and_no_new_tag_row(qtbot) -> None:
    widget = TagCatalogView(mode=FILTER)
    qtbot.addWidget(widget)
    widget.set_catalog(CATALOGUE, [1])

    assert widget.mode_switch.isVisibleTo(widget), "the ANY/ALL switch is the filter variant's own control"
    assert not widget.new_tag.isVisibleTo(widget)
    assert widget.tag_mode() == TAGS_ANY
    widget.mode_switch.all_button.click()
    assert widget.tag_mode() == TAGS_ALL


def test_the_filter_variant_reports_the_mode_it_was_given(qtbot) -> None:
    widget = TagCatalogView(mode=FILTER)
    qtbot.addWidget(widget)
    modes: list[str] = []
    widget.modeChanged.connect(modes.append)

    widget.mode_switch.all_button.click()

    assert modes == [TAGS_ALL]
    widget.set_tag_mode(TAGS_ANY)
    assert widget.tag_mode() == TAGS_ANY and modes == [TAGS_ALL], "selecting it silently is not a change"


# -- the compact picker ----------------------------------------------------


def test_a_picker_with_nothing_says_none(picker: TagPicker) -> None:
    assert picker.text() == "Tags: None"
    assert picker.summary().kind == "none"


def test_a_picker_with_one_tag_names_it(picker: TagPicker) -> None:
    picker.set_assigned([2])

    assert picker.text() == "Tags: Bluff"
    assert picker.toolTip() == "Bluff"


def test_a_picker_with_several_tags_counts_them_and_lists_them_in_the_tooltip(picker: TagPicker) -> None:
    picker.set_assigned([1, 2])

    assert picker.text() == "Tags: 2 selected"
    assert picker.toolTip().splitlines() == ["Mistake", "Bluff"]
    assert picker.accessibleDescription().splitlines() == ["Mistake", "Bluff"]


def test_the_accessible_name_is_the_criterion_and_its_value(picker: TagPicker) -> None:
    picker.setAccessibleName("Tags of this hand")
    picker.set_assigned([1, 2])

    assert picker.accessibleName() == "Tags of this hand: 2 selected"


def test_marking_a_tag_as_set_from_the_outside_is_not_a_toggle(picker: TagPicker) -> None:
    seen: list[tuple[int, bool]] = []
    picker.tagToggled.connect(lambda tag_id, checked: seen.append((tag_id, checked)))

    picker.view().set_assigned([3])

    assert not seen
    assert picker.text() == "Tags: my note.key*"


def test_a_toggle_changes_what_the_picker_says_and_reports_it(picker: TagPicker) -> None:
    seen: list[tuple[int, bool]] = []
    picker.tagToggled.connect(lambda tag_id, checked: seen.append((tag_id, checked)))
    target = next(
        row
        for row in (picker.view().model.item(i) for i in range(picker.view().model.rowCount()))
        if row and row.text() == "Mistake"
    )
    target.setCheckState(Qt.CheckState.Checked)
    assert seen == [(1, True)]
    assert picker.assigned() == (1,)
    assert picker.text() == "Tags: Mistake"


def test_a_picker_holding_a_tag_the_catalogue_lost_says_what_it_can(picker: TagPicker) -> None:
    picker.set_assigned([1, 404])

    assert picker.assigned() == (1,)
    assert picker.text() == "Tags: Mistake"


def test_a_long_value_is_shortened_and_still_said_in_full(picker: TagPicker) -> None:
    picker.setAccessibleName("Tags of this hand")
    picker.set_assigned([1, 2])
    picker.show()
    picker.resize(60, 24)

    assert picker.text().endswith("\u2026"), "a narrow control shortens rather than overflows"
    assert picker.accessibleName().endswith("2 selected")


def test_the_value_a_narrow_control_draws_fits_inside_the_control(picker: TagPicker) -> None:
    """#976: elided for the room left after the icon, the frame and the arrow -- not the whole width."""
    picker.set_assigned([1, 2, 3])
    picker.show()
    picker.resize(picker.minimumWidth(), 24)

    painted = picker.fontMetrics().horizontalAdvance(picker.text())

    assert painted <= picker.text_room(), "the shortened value is no wider than the room it was given"
    assert picker.width() - painted >= CONTROL_ICON_PX + ARROW_ROOM, "the icon and the arrow stay outside the value"


def test_the_floor_is_wide_enough_for_the_label_and_a_value(picker: TagPicker) -> None:
    """#976: "Tags: None" is a value and "Tag\u2026" is not, so the floor is measured, not guessed."""
    picker.show()

    whole = picker.fontMetrics().horizontalAdvance("Tags: None")

    assert picker.minimumWidth() > MIN_CONTROL_WIDTH, "the floor is above the last-resort 56 px"
    assert picker.minimumWidth() - whole >= CONTROL_ICON_PX + ARROW_ROOM, "the label and the value are drawn whole"
    picker.resize(1, 24)
    assert picker.text() == "Tags: None", "the control is never shaved below a legible value"


def test_a_compact_control_keeps_its_value_out_of_the_paint(qtbot) -> None:
    """#976: the row's own control is the icon and the arrow; the value is said, not drawn."""
    widget = TagPicker(mode=ASSIGN, label="Tags", compact=True)
    qtbot.addWidget(widget)
    widget.set_catalog(CATALOGUE, [1])
    widget.show()
    widget.resize(widget.minimumWidth(), 24)

    assert widget.minimumWidth() == MIN_CONTROL_WIDTH
    assert widget.text() == ""
    assert "Mistake" in widget.toolTip()
    assert "Mistake" in widget.accessibleName()


def _ink(widget: TagPicker) -> int:
    """How many pixels of the control's icon are drawn."""
    image = widget.icon().pixmap(widget.iconSize()).toImage()
    return sum(bool(image.pixelColor(x, y).alpha()) for x in range(image.width()) for y in range(image.height()))


def test_a_compact_control_draws_the_tags_it_holds(qtbot) -> None:
    """An arrow type replaces the icon of a QToolButton: the control used to be a bare chevron."""
    widget = TagPicker(mode=ASSIGN, label="Tags", compact=True)
    qtbot.addWidget(widget)
    widget.set_catalog(CATALOGUE)

    assert widget.arrowType() == Qt.ArrowType.NoArrow
    empty, one_wide = _ink(widget), widget.iconSize().width()
    assert empty > 0, "a plain tag stands for the control when nothing is set"
    widget.set_assigned([1, 2])
    assert widget.iconSize().width() > one_wide and _ink(widget) > empty


def test_a_list_opened_at_the_bottom_of_the_screen_stays_on_it(qtbot) -> None:
    """The controls sit in bottom rows: a list opened downwards lost its New tag field."""
    widget = TagPicker(mode=ASSIGN, label="Tags", compact=True)
    qtbot.addWidget(widget)
    room = widget.screen().availableGeometry()
    widget.move(room.right() - 40, room.bottom() - 30)
    widget.show()

    for anchor in (None, room.bottomRight()):
        widget.show_popup(anchor)
        popup = widget.view().window()
        # The offscreen platform draws a 2 px frame around every window it places.
        assert room.adjusted(-2, -2, 2, 2).contains(popup.geometry())
        widget.close_popup()


@pytest.mark.parametrize(
    "host_rule", ["", "QPushButton { min-width: 78px; padding: 4px 8px; }"], ids=["bare", "replayer"]
)
def test_the_list_is_wide_enough_for_the_labels_of_a_translation(qtbot, host_rule) -> None:
    """The fixed 260 px, and the minimum width of the replayer's buttons, cut the French labels."""
    host = QWidget()
    qtbot.addWidget(host)
    host.setStyleSheet(host_rule)
    picker = TagPicker(host, compact=True)
    host.show()
    view = picker.view()
    view.clear_button.setText("Retirer tous les tags de cette main")
    view.manage_button.setText("Gérer les tags de la base…")
    picker.show_popup()
    QApplication.processEvents()

    for button in (view.clear_button, view.manage_button):
        assert button.width() >= button.minimumSizeHint().width()
    picker.close_popup()


def test_a_popup_with_room_opens_under_its_control() -> None:
    size, control = QSize(200, 300), QRect(100, 50, 60, 28)

    assert popup_position(size, control) == QPoint(100, 78)
    assert popup_position(size, control, QPoint(10, 20)) == QPoint(10, 20)


def test_a_click_opens_the_list_and_never_passes_the_checked_state_as_an_anchor(picker: TagPicker) -> None:
    """`clicked(bool)` is not an anchor: the control opens its own list, under itself (#976)."""
    picker.show()
    picker.click()

    assert picker.popup_open, "a click opens the catalogue"
    assert picker.view().window().isVisible(), "the list is on screen, not a window that never showed"
    # Where it lands under the control is show_popup's own path, which the anchor
    # contract below pins; a window manager may add a frame offset to it.
    picker.close_popup()


def test_an_anchor_is_a_point_or_nothing(picker: TagPicker) -> None:
    """A surface placing the popup passes a point; anything else is a mistake, said loudly."""
    with pytest.raises(TypeError, match="takes a QPoint"):
        picker.show_popup(False)  # type: ignore[arg-type]
    assert not picker.popup_open


def test_opening_the_list_asks_for_a_fresh_catalogue_and_focuses_the_search(qtbot, picker: TagPicker) -> None:
    asked: list[bool] = []
    picker.aboutToOpen.connect(lambda: asked.append(True))

    picker.show_popup()
    qtbot.waitExposed(picker.view().window())

    assert asked == [True]
    assert picker.view().search.hasFocus()
    picker.close_popup()


def test_the_picker_button_draws_a_tag_icon_of_its_own(picker: TagPicker) -> None:
    assert not picker.icon().isNull(), "the closed control is recognisable before it is read"


def test_the_picker_is_as_tall_as_a_compact_control(picker: TagPicker) -> None:
    picker.show()

    assert picker.minimumHeight() >= 24


def test_the_picker_says_when_its_list_is_on_screen_and_when_it_leaves(qtbot, picker: TagPicker) -> None:
    states: list[bool] = []
    picker.popupOpenChanged.connect(states.append)

    picker.show_popup()
    qtbot.waitExposed(picker.view().window())
    assert states == [True], "what plays behind the picker holds for as long as the list is open"

    picker.close_popup()
    assert states == [True, False]


def test_a_list_hidden_by_any_route_is_reported_once(qtbot, picker: TagPicker) -> None:
    states: list[bool] = []
    picker.popupOpenChanged.connect(states.append)
    picker.show_popup()
    qtbot.waitExposed(picker.view().window())

    # Escape and a click outside both hide the popup window rather than closing the button.
    picker.view().window().hide()
    picker.view().window().hide()

    assert states == [True, False], "closing twice must not release a hold that is already gone"


def test_the_filter_variant_holds_the_any_all_choice(qtbot) -> None:
    widget = TagPicker(mode=FILTER, label="Tags")
    qtbot.addWidget(widget)
    widget.set_catalog(CATALOGUE, [1])

    assert widget.tag_mode() == TAGS_ANY
    widget.set_tag_mode(TAGS_ALL)
    assert widget.tag_mode() == TAGS_ALL


def test_a_picker_named_for_a_filter_says_so(qtbot) -> None:
    widget = TagPicker(mode=FILTER, label="Tags")
    qtbot.addWidget(widget)
    widget.setAccessibleName("Tag filter")

    assert widget.accessibleName() == "Tag filter: None"


# -- the compact row -------------------------------------------------------


def test_the_row_shows_every_tag_it_has_room_for(qtbot) -> None:
    row = TagChipRow(limit=3)
    qtbot.addWidget(row)
    row.set_tags([visual(tag) for tag in CATALOGUE])

    assert row.chip_labels() == ["Mistake", "Bluff", "my note.key*"]
    assert row.overflow_count() == 0


def test_a_long_row_folds_the_rest_and_still_names_it(qtbot) -> None:
    row = TagChipRow(limit=1)
    qtbot.addWidget(row)
    row.set_tags([visual(tag) for tag in CATALOGUE])

    assert row.chip_labels() == ["Mistake"]
    assert row.overflow_count() == 2
    assert row.toolTip() == "Mistake, Bluff, my note.key*"
    assert row.accessibleDescription() == "3 tags: Mistake, Bluff, my note.key*"


def test_an_empty_row_says_there_is_nothing_rather_than_nothing_at_all(qtbot) -> None:
    row = TagChipRow(empty_text="No tags yet")
    qtbot.addWidget(row)
    row.set_tags([])

    assert not row.chip_labels()
    assert row.toolTip() == "No tags yet"
    assert row.accessibleDescription() == "No tags yet"


def test_a_narrow_row_names_one_tag_and_counts_the_rest(qtbot) -> None:
    """A pane is narrow: one readable name beats two squashed to nothing (#1083)."""
    row = TagChipRow(limit=3)
    qtbot.addWidget(row)
    row.show()
    row.resize(90, 26)
    row.set_tags([visual(tag) for tag in CATALOGUE])

    assert row.chip_labels() == ["Mistake"], "the full name is still the row's"
    assert row.overflow_count() == 2
    name = row.findChild(QLabel, "tagChipName")
    assert name is not None and name.width() > 20, "a chip name is never laid out at nothing"
    assert name.toolTip(), "the whole of the tag stays in its tooltip"
    assert row.toolTip() == "Mistake, Bluff, my note.key*"


def test_a_wider_row_spells_out_more_tags_again(qtbot) -> None:
    row = TagChipRow(limit=3)
    qtbot.addWidget(row)
    row.show()
    row.resize(90, 26)
    row.set_tags([visual(tag) for tag in CATALOGUE])
    assert row.overflow_count() == 2

    row.resize(400, 26)
    qtbot.wait(10)

    assert row.chip_labels() == ["Mistake", "Bluff", "my note.key*"], "the room came back"
    assert row.overflow_count() == 0


def test_an_empty_narrow_row_elides_its_message(qtbot) -> None:
    row = TagChipRow(empty_text="Aucun tag pour l'instant")
    qtbot.addWidget(row)
    row.show()
    row.resize(80, 26)
    row.set_tags([])

    empty = row.findChild(QLabel, "tagEmpty")
    assert empty is not None
    assert empty.text().endswith("\u2026")
    assert empty.toolTip() == "Aucun tag pour l'instant"


def test_a_chip_names_its_tag_and_its_icon(qtbot) -> None:
    row = TagChipRow()
    qtbot.addWidget(row)
    row.set_tags([visual(CATALOGUE[0])])

    chip = row.findChild(QWidget, "tagChip")
    assert chip is not None
    assert chip.accessibleName() == "Mistake, Warning"


def test_a_chip_is_no_shorter_than_a_compact_control(qtbot) -> None:
    row = TagChipRow()
    qtbot.addWidget(row)
    row.set_tags([visual(tag) for tag in CATALOGUE])

    chips = row.findChildren(QWidget, "tagChip")
    assert chips and all(chip.minimumHeight() >= 24 for chip in chips)


def test_a_chip_row_grows_with_the_application_text_size(qtbot) -> None:
    """A reader who enlarged the text gets a taller chip, not a clipped one (#946, #1083)."""
    app = QApplication.instance()
    original = app.font()
    small = TagChipRow()
    qtbot.addWidget(small)
    small.set_tags([visual(CATALOGUE[0])])
    plain = small.findChild(QWidget, "tagChip")
    assert plain is not None and plain.minimumHeight() >= 24

    larger = QFont(original)
    base_point_size = original.pointSizeF()
    if base_point_size <= 0:
        # Some platforms expose the application font in pixels, with no point size.
        # Use a fixed test baseline so the fallback still exercises larger text.
        base_point_size = FALLBACK_POINT_SIZE
    larger.setPointSizeF(base_point_size * 2.5)
    app.setFont(larger)
    try:
        big = TagChipRow()
        qtbot.addWidget(big)
        big.set_tags([visual(CATALOGUE[0])])
        raised = big.findChild(QWidget, "tagChip")
        assert raised is not None
        assert raised.minimumHeight() > plain.minimumHeight()
    finally:
        app.setFont(original)


def test_the_closed_picker_draws_a_value_not_an_empty_box(qtbot) -> None:
    """What the style is asked to draw is the value, so a textless control is impossible."""
    picker = TagPicker(mode=ASSIGN, label="Tags")
    qtbot.addWidget(picker)
    picker.set_catalog(CATALOGUE, [1])
    option = QStyleOptionToolButton()
    picker.initStyleOption(option)

    assert option.text == "Tags: Mistake"
    assert QColor(option.palette.color(option.palette.ColorRole.Text)).isValid()
    assert isinstance(option, QStyleOption)
