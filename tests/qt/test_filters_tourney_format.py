"""The tournament reports' Format card: every tournament, knockouts only or freezeouts only (#447)."""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QComboBox, QGroupBox

from fpdb_3_legacy.Filters import Filters

pytestmark = pytest.mark.qt


class FormatHost:
    """The two Filters methods under test, on a host reduced to what they touch."""

    tourneyFormat = None
    fill = Filters.fillTourneyFormatFrame
    selected = Filters.getTourneyFormat


def test_the_card_offers_every_format_and_starts_on_all(qtbot) -> None:
    host, frame = FormatHost(), QGroupBox()
    qtbot.addWidget(frame)

    host.fill(frame)

    combo = host.tourneyFormat
    assert [combo.itemData(index) for index in range(combo.count())] == ["all", "knockout", "freezeout"]
    assert host.selected() == "all"


def test_the_choice_is_what_the_reports_read(qtbot) -> None:
    host, frame = FormatHost(), QGroupBox()
    qtbot.addWidget(frame)
    host.fill(frame)

    host.tourneyFormat.setCurrentIndex(1)

    assert host.selected() == "knockout"


def test_filter_card_keeps_combo_inside_its_group_box(qtbot) -> None:
    filters = Filters.__new__(Filters)  # pylint: disable=no-value-for-parameter
    filters._rows = []
    card = Filters._create_card_container(
        filters,
        "Format",
        lambda frame: FormatHost.fill(FormatHost(), frame),
    )
    qtbot.addWidget(card)
    card.resize(260, card.sizeHint().height())
    card.show()
    qtbot.waitExposed(card)

    group = card.findChild(QGroupBox)
    combo = card.findChild(QComboBox)
    assert group is not None and combo is not None
    assert combo.geometry().bottom() <= group.rect().bottom()


def test_a_report_without_the_card_reads_every_tournament() -> None:
    assert FormatHost().selected() == "all"
