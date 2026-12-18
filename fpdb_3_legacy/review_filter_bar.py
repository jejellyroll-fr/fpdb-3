"""The one review filter a Hand Viewer shows: All / Favorites / To review / Reviewed (#976).

The cash viewer used to offer the review state in a plain combo box sitting beside
the splash-pot one, and a person reading the row had two unlabelled selectors to
tell apart. This is the answer the issue asks for: one control, four exclusive
buttons, its own name, and a caption that says which question it answers -- never
the splash pot's. What it narrows is a :class:`ReviewFilter`, so the states, the
tags inside them and the draft/applied rule live in one place (#951, #976).

The widget owns no query: it reports the state that was chosen and a viewer
decides when to read the population for it.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QButtonGroup, QHBoxLayout, QLabel, QPushButton, QWidget

from fpdb_3_legacy.hand_review_filter import (
    FILTER_ALL,
    FILTER_FAVORITES,
    FILTER_REVIEWED,
    FILTER_STATES,
    FILTER_TO_REVIEW,
)
from fpdb_3_legacy.i18n import gettext as _

__all__ = ["ReviewStateBar"]


def _labels() -> dict[str, str]:
    """What each state is called, translated where the control is built, not at import."""
    return {
        FILTER_ALL: _("All hands"),
        FILTER_FAVORITES: _("Favorites"),
        FILTER_TO_REVIEW: _("To review"),
        FILTER_REVIEWED: _("Reviewed"),
    }


def _descriptions() -> dict[str, str]:
    """What choosing each state shows, in the words of its tooltip and description."""
    return {
        FILTER_ALL: _("Every hand the filters on the left match"),
        FILTER_FAVORITES: _("Only the hands you marked as favorites"),
        FILTER_TO_REVIEW: _("Favorite hands you have not reviewed yet"),
        FILTER_REVIEWED: _("Favorite hands you have already reviewed"),
    }


class ReviewStateBar(QWidget):  # pylint: disable=too-many-instance-attributes  # four buttons and their group
    """Four exclusive answers to one question, with the group that keeps them exclusive.

    The buttons are the idiom the tag catalogue's ANY/ALL pair already uses, so a
    person meets the same shape twice rather than two different controls for the
    same kind of choice. The caption and the accessible name say *review*, which is
    what keeps this filter apart from the splash-pot selector beside it.
    """

    #: The state that was chosen: one of ``FILTER_STATES``.
    stateChanged = Signal(str)  # noqa: N815

    def __init__(self, parent: QWidget | None = None, *, state: str = FILTER_ALL, caption: bool = True) -> None:
        super().__init__(parent)
        self.setObjectName("reviewStateBar")
        self._state = state
        self.buttons: dict[str, QPushButton] = {}
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        if caption:
            row.addWidget(QLabel(_("Review:")))
        labels = _labels()
        descriptions = _descriptions()
        for index, name in enumerate(FILTER_STATES):
            button = QPushButton(labels[name])
            button.setObjectName(f"reviewState_{name}")
            button.setCheckable(True)
            button.setProperty("reviewState", name)
            button.setToolTip(descriptions[name])
            button.setAccessibleName(labels[name])
            button.setAccessibleDescription(button.toolTip())
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            self.group.addButton(button, index)
            self.buttons[name] = button
            row.addWidget(button)
        self.buttons[state].setChecked(True)
        self.group.buttonClicked.connect(self._clicked)
        self.setAccessibleName(_("Review filter"))
        self.setAccessibleDescription(
            _("Which favorite hands to show, by where they are in your review. Not the splash-pot filter.")
        )
        self.setToolTip(self.accessibleDescription())

    def state(self) -> str:
        """The state it holds now."""
        return self._state

    def set_state(self, state: str) -> None:
        """Show other hands without announcing a choice, for a change made elsewhere."""
        if state not in self.buttons:
            raise ValueError(f"Unsupported review filter state: {state!r}")
        self._state = state
        self.buttons[state].setChecked(True)

    def _clicked(self, button: QPushButton) -> None:
        """Report the state the person chose; the group keeps the other three off."""
        state = str(button.property("reviewState"))
        if state == self._state:
            # The group lets a checked button be clicked again; it is still checked,
            # and nothing about the population changed, so nothing is announced.
            button.setChecked(True)
            return
        self._state = state
        self.stateChanged.emit(state)
