"""The multi-select as the view of the legacy check boxes (#951)."""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QApplication, QCheckBox, QGroupBox, QVBoxLayout

from fpdb_3_legacy.filter_checkbox_mirror import CheckboxMirror
from fpdb_3_legacy.filter_model import Selection

pytestmark = pytest.mark.qt


def build(qtbot, labels: dict[str, str], **kwargs) -> tuple[dict[str, QCheckBox], CheckboxMirror]:
    frame = QGroupBox()
    qtbot.addWidget(frame)
    layout = QVBoxLayout(frame)
    boxes = {key: QCheckBox(text) for key, text in labels.items()}
    for box in boxes.values():
        box.setChecked(True)
    mirror = CheckboxMirror(frame, layout, boxes, **kwargs)
    mirror.frame = frame  # type: ignore[attr-defined]  # keeps the Qt parent alive for the test
    return boxes, mirror


def settle() -> None:
    QApplication.processEvents()


def test_view_mirrors_the_boxes(qtbot) -> None:
    boxes, mirror = build(qtbot, {"a": "Alpha", "b": "Beta"})
    assert mirror.select.selection() == Selection.all()
    boxes["a"].setChecked(False)
    settle()
    assert mirror.select.selection() == Selection.subset(["b"])
    assert mirror.select.text() == "Beta"


def test_choosing_in_the_view_checks_the_boxes(qtbot) -> None:
    boxes, mirror = build(qtbot, {"a": "Alpha", "b": "Beta", "c": "Gamma"})
    mirror.select.set_selection(Selection.subset(["a", "c"]))
    assert [b.isChecked() for b in boxes.values()] == [True, False, True]
    mirror.select.set_selection(Selection.none())
    assert not any(b.isChecked() for b in boxes.values())


def test_the_cascade_hides_and_disables_values_the_view_stops_offering(qtbot) -> None:
    boxes, mirror = build(qtbot, {"a": "Alpha", "b": "Beta", "c": "Gamma"})
    for key in ("a", "c"):  # what update_*_for_hero does to a value the hero never played
        boxes[key].setChecked(False)
        boxes[key].setEnabled(False)
        boxes[key].setVisible(False)
    settle()
    assert mirror.offered() == ["b"]
    assert mirror.select.option_ids() == ["b"]
    assert mirror.select.selection() == Selection.all()
    # A write from the view leaves the unavailable boxes alone.
    mirror.select.set_selection(Selection.none())
    assert not boxes["b"].isChecked()
    assert not boxes["a"].isEnabled()


def test_showing_the_boxes_never_opens_a_stray_window(qtbot) -> None:
    boxes, _mirror = build(qtbot, {"a": "Alpha", "b": "Beta"})
    for box in boxes.values():
        box.setVisible(True)
    settle()
    assert not any(box.isVisible() and box.isWindow() for box in boxes.values())
    assert all(not box.isWindow() for box in boxes.values())


def test_many_changes_rebuild_the_list_once(qtbot) -> None:
    boxes, mirror = build(qtbot, {str(i): f"v{i}" for i in range(50)})
    rebuilds: list[int] = []
    original = mirror.refresh
    mirror.refresh = lambda: (rebuilds.append(1), original())[1]  # type: ignore[method-assign]
    for box in boxes.values():
        box.setChecked(False)
        box.setChecked(True)
    settle()
    assert len(rebuilds) == 1


def test_group_and_numeric_order_are_passed_through(qtbot) -> None:
    _boxes, mirror = build(
        qtbot,
        {"10,0,USD": "$10", "2,0,USD": "$2", "5,0,EUR": "€5"},
        group_of=lambda k: k.split(",")[2],
        sort_key_of=lambda k: (int(k.split(",")[0]),),
    )
    assert mirror.select.option_ids() == ["5,0,EUR", "2,0,USD", "10,0,USD"]
