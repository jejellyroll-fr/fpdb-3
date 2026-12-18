"""The one review filter of a Hand Viewer, as a control (#976).

Four exclusive answers to one question, a caption that says which question it is,
and an announcement only when the answer changed: a viewer that reloads on a
re-announced state reloads for nothing, and a person tabbing through the row meets
four buttons they can read and name.
"""

from __future__ import annotations

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel

from fpdb_3_legacy.hand_review_filter import (
    FILTER_ALL,
    FILTER_FAVORITES,
    FILTER_REVIEWED,
    FILTER_STATES,
    FILTER_TO_REVIEW,
)
from fpdb_3_legacy.review_filter_bar import ReviewStateBar

pytestmark = pytest.mark.qt


@pytest.fixture
def review_bar(qtbot) -> ReviewStateBar:
    widget = ReviewStateBar()
    qtbot.addWidget(widget)
    return widget


def test_the_bar_offers_the_four_states_and_only_one_is_checked(review_bar: ReviewStateBar) -> None:
    assert tuple(review_bar.buttons) == FILTER_STATES
    assert review_bar.state() == FILTER_ALL
    assert [name for name, button in review_bar.buttons.items() if button.isChecked()] == [FILTER_ALL]
    assert all(button.isCheckable() for button in review_bar.buttons.values())


def test_choosing_another_state_announces_it_once_and_unchecks_the_others(review_bar: ReviewStateBar) -> None:
    announced: list[str] = []
    review_bar.stateChanged.connect(announced.append)

    review_bar.buttons[FILTER_TO_REVIEW].click()

    assert announced == [FILTER_TO_REVIEW]
    assert review_bar.state() == FILTER_TO_REVIEW
    assert [name for name, button in review_bar.buttons.items() if button.isChecked()] == [FILTER_TO_REVIEW]


def test_clicking_the_state_already_chosen_announces_nothing(review_bar: ReviewStateBar) -> None:
    """Nothing about the population changed, so nothing is read again for it."""
    announced: list[str] = []
    review_bar.stateChanged.connect(announced.append)
    review_bar.buttons[FILTER_FAVORITES].click()
    announced.clear()

    review_bar.buttons[FILTER_FAVORITES].click()

    assert not announced
    assert review_bar.state() == FILTER_FAVORITES


def test_a_state_set_from_the_outside_is_not_an_announcement(review_bar: ReviewStateBar) -> None:
    announced: list[str] = []
    review_bar.stateChanged.connect(announced.append)

    review_bar.set_state(FILTER_REVIEWED)

    assert not announced
    assert review_bar.state() == FILTER_REVIEWED
    assert review_bar.buttons[FILTER_REVIEWED].isChecked()


def test_an_unknown_state_is_refused_rather_than_shown(review_bar: ReviewStateBar) -> None:
    with pytest.raises(ValueError):
        review_bar.set_state("unreviewed")


def test_every_button_is_reachable_by_keyboard_and_named_for_a_reader(review_bar: ReviewStateBar) -> None:
    for name, button in review_bar.buttons.items():
        assert button.focusPolicy() == Qt.FocusPolicy.StrongFocus, f"{name} is reachable with Tab"
        assert button.text() == button.accessibleName(), f"{name} is read as it is written"
        assert button.toolTip(), f"{name} says what choosing it shows"


def test_the_bar_says_it_is_the_review_filter_and_not_the_splash_pot(review_bar: ReviewStateBar) -> None:
    """The two selectors sit side by side in one row: their names keep them apart."""
    assert review_bar.accessibleName() == "Review filter"
    assert "splash-pot" in review_bar.accessibleDescription()
    assert review_bar.toolTip() == review_bar.accessibleDescription()
    assert "Review:" in [label.text() for label in review_bar.findChildren(QLabel)]
