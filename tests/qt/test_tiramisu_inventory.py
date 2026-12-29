"""Inventory groups and actions remain bound to visible registry IDs."""

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication

from fpdb_3_legacy.tiramisu import installs, inventory, manager, settings

pytestmark = pytest.mark.qt


def records(tmp_path, count=6):
    kinds = [installs.PACKAGED, installs.SOURCE, installs.SOURCE, "unknown"]
    result = {}
    for i in range(count):
        identifier = f"id-{i:04d}"
        result[identifier] = settings.RegisteredInstallation(
            identifier, str(tmp_path / ("Copy" if i % 2 else "copy") / str(i)),
            kind=kinds[i % len(kinds)], alias="Same name",
            source_metadata={"git_checkout": "true" if i % 4 == 1 else "false",
                             "revision": "abcd", **({"date": "2026-01-01"} if i % 2 else {})},
        )
    return result


def find_row(dialog, identifier):
    for i in range(dialog.tree.topLevelItemCount()):
        group = dialog.tree.topLevelItem(i)
        for j in range(group.childCount()):
            row = group.child(j)
            if row.data(0, Qt.ItemDataRole.UserRole) == identifier:
                return row
    raise AssertionError(identifier)


def test_group_counts_filter_sort_and_hidden_actions(qtbot, tmp_path):
    dialog = inventory.InventoryDialog({})
    qtbot.addWidget(dialog)
    data = records(tmp_path, 1200)
    statuses = {identifier: "Ready" if i % 2 else "Broken environment" for i, identifier in enumerate(data)}
    dialog.set_records(data, statuses, {"id-0001": ("release", "development")})
    dialog.show()
    assert dialog.count.text() == "1200 of 1200 installations"
    assert dialog.tree.topLevelItemCount() == 4
    row = find_row(dialog, "id-0001")
    dialog.tree.setCurrentItem(row)
    assert dialog.selected_id() == "id-0001"
    assert row.text(6) == "Copy A, Copy B"
    actions = []
    dialog.action_requested.connect(lambda action, identifier: actions.append((action, identifier)))
    dialog._action("release")
    assert actions == [("release", "id-0001")]
    dialog.status_filter.setCurrentText("Broken environment")
    assert dialog.count.text() == "600 of 1200 installations"
    assert find_row(dialog, "id-0001") is row
    assert dialog.selected_id() is None
    dialog._action("release")
    assert len(actions) == 1
    dialog.status_filter.setCurrentText("All statuses")
    dialog.tree.sortItems(1, Qt.SortOrder.AscendingOrder)
    first = find_row(dialog, "id-0002")
    dialog.tree.setCurrentItem(first)
    dialog._action("copy")
    assert QGuiApplication.clipboard().text() == data["id-0002"].location
    first.parent().setExpanded(False)
    assert dialog.selected_id() is None
    dialog._action("open")
    assert len(actions) == 1


def test_preferences_and_selection_survive_refresh_and_restart(qtbot, tmp_path):
    widget = manager.BuildManager(visible=True)
    qtbot.addWidget(widget)
    data = records(tmp_path)
    widget.set_records(data, {}, {})
    widget._show_inventory()
    dialog = widget._inventory
    assert dialog is not None
    row = find_row(dialog, "id-0001")
    dialog.tree.setCurrentItem(row)
    dialog.column_menu.actions()[3].setChecked(False)
    dialog.tree.sortItems(1, Qt.SortOrder.DescendingOrder)
    row.parent().setExpanded(False)
    prefs = widget._inventory_preferences
    path = tmp_path / "settings.json"
    settings.save(settings.Settings(inventory_preferences=prefs), path)
    restored = settings.load(path).inventory_preferences
    assert restored == prefs
    new = inventory.InventoryDialog(restored)
    qtbot.addWidget(new)
    new.set_records(data, {}, {})
    assert new.tree.isColumnHidden(3)
    assert new.tree.sortColumn() == 1
    assert not find_row(new, "id-0001").parent().isExpanded()
    dialog.tree.setCurrentItem(find_row(dialog, "id-0002"))
    widget.set_records(dict(reversed(list(data.items()))), {}, {})
    assert dialog.selected_id() == "id-0002"


def test_no_action_on_group_or_hidden_selection_and_no_launch_on_activation(qtbot, tmp_path):
    widget = manager.BuildManager(visible=True)
    qtbot.addWidget(widget)
    data = records(tmp_path)
    widget.set_records(data, {}, {})
    launches, assignments = [], []
    widget.activated.connect(launches.append)
    widget.assign_requested.connect(lambda *args: assignments.append(args))
    widget._show_inventory()
    dialog = widget._inventory
    dialog.tree.setCurrentItem(find_row(dialog, "id-0001"))
    dialog.tree.itemActivated.emit(dialog.tree.currentItem(), 0)
    assert not launches and not assignments
    dialog.filter.setText("absent")
    dialog._action("development")
    assert not assignments


def test_recovery_actions_follow_selected_status(qtbot, tmp_path):
    dialog = inventory.InventoryDialog({})
    qtbot.addWidget(dialog)
    data = records(tmp_path)
    dialog.set_records(data, {"id-0001": "Broken environment", "id-0002": "Unavailable"}, {})
    dialog.tree.setCurrentItem(find_row(dialog, "id-0001"))
    assert dialog.buttons["setup"].isEnabled()
    assert "Python" in dialog.details.text()
    dialog.tree.setCurrentItem(find_row(dialog, "id-0002"))
    assert dialog.buttons["relink"].isEnabled()
    assert not dialog.buttons["open"].isEnabled()
    actions = []
    dialog.action_requested.connect(lambda *args: actions.append(args))
    dialog._action("open")
    dialog._action("relink")
    assert actions == [("relink", "id-0002")]


def test_inventory_recovery_selects_the_same_manager_record(qtbot, tmp_path):
    widget = manager.BuildManager(visible=True)
    qtbot.addWidget(widget)
    data = records(tmp_path)
    widget.set_records(data, {}, {})
    widget.filter.setText("no match")
    seen = []
    widget.setup_requested.connect(lambda identifier: seen.append((identifier, widget.selected_identifier())))
    widget.relink_requested.connect(lambda identifier: seen.append((identifier, widget.selected_identifier())))
    widget._inventory_action("setup", "id-0001")
    widget._inventory_action("relink", "id-0002")
    assert seen == [("id-0001", "id-0001"), ("id-0002", "id-0002")]


def test_group_order_platform_and_scan_state(qtbot, tmp_path):
    widget = manager.BuildManager(visible=True)
    qtbot.addWidget(widget)
    data = records(tmp_path)
    unsupported = installs.Installation(
        root=tmp_path, kind=installs.PACKAGED, entry=tmp_path / "fpdb.exe",
        checks=(installs.Check(installs.PROBLEM, "Other operating system", code="unsupported_platform"),),
    )
    broken = installs.Installation(root=tmp_path, kind=installs.SOURCE, entry=tmp_path / "fpdb.pyw",
                                   checks=(installs.Check(installs.PROBLEM, "Missing Python"),))
    widget.set_records(data, {"id-0000": unsupported, "id-0001": broken}, {})
    widget._show_inventory()
    dialog = widget._inventory
    assert dialog is not None
    for order in (Qt.SortOrder.AscendingOrder, Qt.SortOrder.DescendingOrder):
        dialog.tree.sortItems(1, order)
        assert [dialog.tree.topLevelItem(i).data(0, Qt.ItemDataRole.UserRole)
                for i in range(dialog.tree.topLevelItemCount())] == list(inventory.GROUPS)
    dialog.tree.setCurrentItem(find_row(dialog, "id-0000"))
    assert "another operating system" in dialog.details.text()
    assert not dialog.buttons["open"].isEnabled()
    dialog.tree.setCurrentItem(find_row(dialog, "id-0001"))
    assert dialog.buttons["setup"].isEnabled()
    widget.set_scanning(True, "Scanning")
    assert not dialog.buttons["setup"].isEnabled()
    widget.set_scanning(False, "Done")
    assert dialog.buttons["setup"].isEnabled()


def test_inventory_distinguishes_nested_roots_and_resolves_aliases(qtbot, tmp_path):
    registry = settings.Settings()
    first, second = tmp_path / "outer" / "copy", tmp_path / "outer" / "nested" / "copy"
    first.mkdir(parents=True)
    second.mkdir(parents=True)
    a = registry.register(first, kind=installs.SOURCE)
    b = registry.register(second, kind=installs.SOURCE)
    assert a.identifier != b.identifier
    alias = tmp_path / "alias"
    try:
        alias.symlink_to(first, target_is_directory=True)
    except OSError:
        pytest.skip("Directory symlinks are unavailable")
    assert registry.register(alias, kind=installs.SOURCE).identifier == a.identifier
    dialog = inventory.InventoryDialog({})
    qtbot.addWidget(dialog)
    dialog.set_records(registry.installations, {}, {})
    dialog.tree.setCurrentItem(find_row(dialog, b.identifier))
    dialog._action("copy")
    assert QGuiApplication.clipboard().text() == str(second)
