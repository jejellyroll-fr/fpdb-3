from __future__ import annotations

import pytest

from fpdb_3_legacy.ring_stats import controller


def test_position_rates_use_independent_opportunities_and_preserve_missing() -> None:
    columns = ["plposition", "n", "vpip_hits", "vpip_chances", "vpip_covered",
               "pfr_hits", "pfr_chances", "pfr_covered", "currency", "net"]
    aggregate = controller.RingStatsController._aggregate_positions
    rows = [("S", 4, 4, 4, 4, 0, 0, 4, "EUR", 5),
            ("SB", 4, 1, 4, 4, 1, 4, 4, "USD", 7)]
    result = aggregate(rows, columns)["SB"]
    assert (result["n"], result["vpip"], result["pfr"]) == (8, 62.5, 25)
    assert result["net_by_currency"] == {"EUR": 5, "USD": 7}
    assert result["net"] is None
    split = [("S", 10, 1, 1, 10, 1, 1, 10, "EUR", 0),
             ("S", 10, 0, 9, 10, 0, 9, 10, "EUR", 0)]
    assert aggregate(split, columns)["SB"]["vpip"] == 10
    assert aggregate([("S", 20, 1, 10, 20, 1, 10, 20, "EUR", 0)], columns)["SB"]["pfr"] == 10
    assert aggregate([("S", 10, 0, 0, 10, 0, 0, 10, "EUR", 0)], columns)["SB"]["vpip"] is None
    assert aggregate([("S", 10, 0, 10, 10, 0, 10, 10, "EUR", 0)], columns)["SB"]["pfr"] == 0
    legacy = aggregate([("S", 10, -999, 50)], ["plposition", "n", "vpip", "pfr"])["SB"]
    assert legacy["vpip"] is None and legacy["pfr"] is None
    assert legacy["vpip_covered"] == 0


def test_position_projection_counts_only_known_paired_facts() -> None:
    import sqlite3
    from types import SimpleNamespace

    from fpdb_3_legacy.sql_queries_player_detailed import player_detailed_report_queries

    host = SimpleNamespace(
        sql=SimpleNamespace(query=player_detailed_report_queries("sqlite")),
        db=SimpleNamespace(backend=3),
        columns=[["pname", "", False, False], ["plposition", "", False, False]],
        _detail_sql="",
    )
    filters = SimpleNamespace(get_limits_where_clause=lambda _: "")
    sql = controller.RingStatsController._get_refined_sql(
        host, "playerDetailedStats", False, filters, [1], [1], [], None, [], ["2020", "2030"],
        ["holdem"], ["EUR"], 0, force_position=True,
    )
    import re
    projection = re.search(r"(,sum\(case when .*?)(?=,case when sum\(cast\(hp.street0VPIChance)", sql, re.S).group(1)
    db = sqlite3.connect(":memory:")
    try:
        db.execute("create table hp(street0VPI, street0VPIChance, street0Aggr, street0AggrChance)")
        db.executemany("insert into hp values(?,?,?,?)", [(1, 1, 0, 0), (0, 1, 1, 1),
                                                         (None, 1, -999, 1), (0, 0, 0, 1)])
        hits, chances, covered, p_hits, p_chances, p_covered = db.execute(  # nosec B608  # nosemgrep - projection comes from the fixed report builder
            "select " + projection.lstrip().removeprefix(",") + " from hp"
        ).fetchone()
        assert (hits, chances, covered, p_hits, p_chances, p_covered) == (1, 2, 3, 1, 2, 3)
    finally:
        db.close()


def test_position_roles_preserve_nine_handed_identity_and_sparse_selections() -> None:
    aggregate = controller.RingStatsController._aggregate_positions
    columns = ["plposition", "n", "position_seats", "position_base", "currency", "net"]
    codes = ["S", "B", "0", "1", "2", "3", "4", "5", "6"]
    rows = [(code, 1, 9, "hold", "EUR", i + 1) for i, code in enumerate(codes)]
    result = aggregate(rows, columns)
    assert len(result) == 9
    assert result["CO"]["net"] == 4
    assert result["HJ"]["net"] == 5
    assert sum(r["n"] for r in result.values()) == 9
    assert sum(r["net"] for r in result.values()) == 45
    assert aggregate(list(reversed(rows)), columns) == result
    sparse = aggregate([rows[2], rows[3]], columns)
    assert set(sparse) == {"Btn", "CO"}
    six = aggregate([(code, 1, 6, "hold", "EUR", i + 1)
                     for i, code in enumerate(codes[:6])], columns)
    assert six["CO"]["net"] == 4 and sum(r["net"] for r in six.values()) == 21
    mixed = aggregate([("S", 1, 2, "hold", "EUR", 5), ("SB", 1, 6, "hold", "USD", 7),
                       ("?", 1, 6, "stud", "EUR", 3)], columns)
    assert len(mixed) == 3
    assert any(r["role"] == "Btn/SB" for r in mixed.values())
    assert any("Unclassified" in r["role"] for r in mixed.values())
    aliases = aggregate([("S", 1, 6, "hold", "EUR", 5), ("SB", 1, 6, "hold", "USD", 7)], columns)
    assert aliases["SB"]["n"] == 2 and aliases["SB"]["net"] is None
    capacities = aggregate([("1", 1, 6, "hold", "EUR", 5, 6), ("1", 1, 6, "hold", "EUR", 7, 9)],
                           columns + ["position_capacity"])
    assert capacities["6-seat · CO"]["net"] == 5
    assert capacities["9-seat · CO"]["net"] == 7


@pytest.mark.qt
def test_position_view_links_selection_and_clears_stale_rows(qapp) -> None:
    from fpdb_3_legacy.ring_stats.views.positional_view import PositionalTab

    app = qapp
    rows = controller.RingStatsController._aggregate_positions(
        [("0", 2, 6, "hold", "EUR", 3), ("1", 3, 6, "hold", "EUR", -2)],
        ["plposition", "n", "position_seats", "position_base", "currency", "net"],
    )
    tab = PositionalTab()
    tab.resize(960, 450)
    tab.update_position_data(rows)
    tab.show()
    app.processEvents()
    tab._buttons["CO"].click()
    assert tab.selected_role == "CO"
    assert tab.comparison.item(tab.comparison.currentRow(), 0).text() == "CO"
    tab.resize(640, 350)
    app.processEvents()
    assert tab.table_widget.isHidden()
    assert tab.selected_role == "CO"
    tab.clear_positions()
    assert tab.comparison.rowCount() == 0 and not tab.detail.text()
    tab.update_position_data(rows)
    assert tab.selected_role == "CO"
    tab.close()


@pytest.mark.qt
def test_position_source_pages_match_independent_actor_hand_oracle(tmp_path, qtbot) -> None:
    import sqlite3
    from types import SimpleNamespace

    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    from fpdb_3_legacy.ring_stats.views.positional_view import PositionHandsDialog

    path = tmp_path / "synthetic.sqlite"
    conn = sqlite3.connect(path)
    conn.executescript("""
        create table Hands(id, seats, sourceResolved, startTime);
        create table Gametypes(id, base);
        create table Sites(id, name);
        create table HandsPlayers(handId, playerId, position, street0VPI, street0VPIChance,
                                  street0Aggr, street0AggrChance, game, site);
        insert into Hands values(1,6,1,10),(2,6,1,2),(3,6,0,3),(4,9,1,4),(5,6,1,5),(6,6,1,6),(7,6,1,7),(8,6,1,8);
        insert into Gametypes values(1,'hold');
        insert into Sites values(1,'Room A'),(2,'Room B');
        insert into HandsPlayers values
          (1,11,'S',1,1,0,1,1,1),(1,12,'S',1,1,1,1,1,1),
          (2,11,'S',0,1,0,0,1,2),(3,11,'S',1,1,0,1,1,1),
          (4,11,'S',1,1,0,1,1,1),(2,13,'S',1,1,0,1,1,2),
          (5,11,'B',1,1,0,1,1,1),(6,11,'S',0,0,0,0,1,1),
          (7,11,'S',0,0,0,0,1,1),(8,11,'S',null,1,null,1,1,1);
    """)
    conn.close()
    source = """select count(1) from HandsPlayers hp
        join Hands h on h.id=hp.handId join Gametypes gt on gt.id=hp.game
        join Sites s on s.id=hp.site
        where h.sourceResolved = 1 and hp.playerId in (11,12)
        group by hp.position"""
    row = {"source_positions": ["S"], "position_seats": 6, "position_base": "hold"}

    def sql(subset, limit=101, offset=0, descending=True):
        return controller.position_source_sql(source, row, subset, mysql=False, limit=limit,
                                              offset=offset, descending=descending)

    conn = sqlite3.connect(path)
    try:
        assert [(h, p) for h, p, _ in conn.execute(sql("all"))] == [
            (1, 12), (1, 11), (8, 11), (7, 11), (6, 11), (2, 11)]
        assert [(h, p) for h, p, _ in conn.execute(sql("vpip_no_raise"))] == [(1, 11)]
        assert [(h, p) for h, p, _ in conn.execute(sql("pfr"))] == [(1, 12)]
        assert [(h, p) for h, p, _ in conn.execute(sql("all", 1, 1, False))] == [(6, 11)]
    finally:
        conn.close()
    db = SimpleNamespace(create_worker_connection=lambda: sqlite3.connect(path))
    opened = []
    current = [True]
    dialog = PositionHandsDialog(db, sql, lambda: current[0], opened.append, "SB", "vpip")
    dialog.show()
    qtbot.waitUntil(lambda: dialog.table.rowCount() == 2, timeout=5000)
    dialog.subset.setCurrentIndex(dialog.subset.findData("vpip_no_raise"))
    qtbot.waitUntil(lambda: dialog.table.rowCount() == 1, timeout=5000)
    dialog.table.selectRow(0)
    QTest.keyClick(dialog.table, Qt.Key.Key_Return)
    assert opened == [1]
    dialog.replay.click()
    assert opened == [1, 1]
    qtbot.wait(50)
    point = dialog.table.visualItemRect(dialog.table.item(0, 0)).center()
    QTest.mouseClick(dialog.table.viewport(), Qt.MouseButton.LeftButton, pos=point)
    QTest.mouseDClick(dialog.table.viewport(), Qt.MouseButton.LeftButton, pos=point)
    assert opened == [1, 1, 1]
    dialog._page_done("0", [(99, 99, "stale")], [])
    assert dialog.table.item(0, 0).text() == "1"
    current[0] = False
    dialog.replay.click()
    assert opened == [1, 1, 1]
    other = PositionHandsDialog(db, sql, lambda: True, opened.append, "SB", "pfr")
    other.show()
    qtbot.waitUntil(lambda: other.table.rowCount() == 1, timeout=5000)
    assert other.subset.currentData() == "pfr"
    other.close()
    dialog.close()


@pytest.mark.qt
def test_position_dialog_can_close_while_a_query_is_running(qtbot) -> None:
    import sqlite3
    import threading
    from types import SimpleNamespace

    from fpdb_3_legacy.ring_stats.base import DbWorker
    from fpdb_3_legacy.ring_stats.views.positional_view import PositionHandsDialog

    release = threading.Event()

    def connect():
        release.wait(5)
        return sqlite3.connect(":memory:")

    dialog = PositionHandsDialog(SimpleNamespace(create_worker_connection=connect),
                                 lambda *_: "select 1, 2, 'room'", lambda: True, lambda _: None, "SB", "all")
    worker = DbWorker._started[-1]
    dialog.close()
    release.set()
    qtbot.waitUntil(worker.isFinished, timeout=5000)


def test_debug_log_uses_configured_logger(monkeypatch) -> None:
    messages: list[str] = []
    monkeypatch.setattr(controller.log, "debug", messages.append)

    controller.debug_log("positions refreshed")

    assert messages == ["positions refreshed"]


def test_dashboard_kpis_preserve_single_result_currency() -> None:
    result = [
        (10, 125.0, 20.0, 15.0, 5.0, 2.0, "USD"),
        (30, -25.0, 40.0, 25.0, 10.0, 4.0, "USD"),
    ]
    colnames = ["n", "net", "vpip", "pfr", "pf3", "aggfac", "currency"]

    stats = controller.RingStatsController._calculate_dashboard_kpis(object(), result, colnames)

    assert stats["hands"] == 40
    assert stats["net"] == 100.0
    assert stats["currency"] == "USD"


def test_game_summary_labels_unknown_stakes_without_breaking_known_levels() -> None:
    colnames = ["minbigblind", "maxbigblind", "limittype", "category", "name", "currency", "ante", "fast"]
    unknown = (None, None, "nl", "holdem", "Bovada", "play", 0, 0)
    known = (200, 400, "nl", "holdem", "Bovada", "play", 0, 0)

    assert controller._format_game_summary(unknown, colnames) == f"nl Holdem Bovada play {controller._('Unknown stakes')}"
    assert controller._format_game_summary(known, colnames) == "nl Holdem Bovada play 2 - 4"


def test_async_is_the_default_outside_a_test_run(monkeypatch) -> None:
    """The DbWorker threads must actually be used in production.

    ``async_mode`` was decided by ``"unittest" not in sys.modules``, and
    ``fpdb_3_legacy.interlocks`` -- imported by fpdb.pyw at startup -- imported
    ``doctest``, which imports ``unittest``. Every real session therefore looked
    like a test run and ran all four Ring Player Stats queries, plus every model
    it builds from them, on the GUI thread.
    """
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setitem(controller.sys.modules, "unittest", controller.sys)
    monkeypatch.delitem(controller.sys.modules, "pytest", raising=False)

    assert controller.running_under_test() is False


def test_pytest_still_forces_the_synchronous_path(monkeypatch) -> None:
    monkeypatch.setitem(controller.sys.modules, "pytest", controller.sys)

    assert controller.running_under_test() is True


def test_the_current_test_env_var_is_enough_on_its_own(monkeypatch) -> None:
    monkeypatch.delitem(controller.sys.modules, "pytest", raising=False)
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "test_x (call)")

    assert controller.running_under_test() is True


def test_importing_interlocks_does_not_look_like_a_test_run() -> None:
    """The specific import chain that produced the bug, pinned at the source.

    Asserting on sys.modules cannot work here -- pytest has already imported
    unittest by the time this runs -- so the check is that the module the GUI
    imports at startup no longer drags doctest in at import time.
    """
    import ast
    import pathlib

    source = pathlib.Path(controller.__file__).parent.parent / "interlocks.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))
    module_level = [node for node in tree.body if isinstance(node, (ast.Import, ast.ImportFrom))]
    imported = {alias.name.split(".")[0] for node in module_level if isinstance(node, ast.Import) for alias in node.names}

    assert "doctest" not in imported
    assert "unittest" not in imported


class StaleSender:
    """Stands in for the DbWorker whose result is being delivered."""

    def __init__(self, generation: int) -> None:
        self.generation = generation


class GuardHost:
    """The real guard, on a host reduced to the two things it reads.

    Borrowing the function rather than instantiating a RingStatsController
    keeps the test off QObject construction while still exercising the
    shipped implementation.
    """

    is_current_result = controller.RingStatsController.is_current_result

    def __init__(self, current: int, sender_generation: int | None) -> None:
        self._generation = current
        self._sender = None if sender_generation is None else StaleSender(sender_generation)

    def sender(self) -> StaleSender | None:
        return self._sender


def test_a_result_from_the_current_refresh_is_kept() -> None:
    assert GuardHost(current=4, sender_generation=4).is_current_result() is True


def test_a_result_from_a_superseded_refresh_is_discarded() -> None:
    """The race disconnecting signals cannot close.

    ``shutdown_workers`` only reaches workers that are still running, so a query
    that finished before the user changed the filters still has its callback
    queued for the GUI thread -- and it is delivered after the new refresh has
    begun.
    """
    assert GuardHost(current=5, sender_generation=4).is_current_result() is False


def test_a_direct_call_with_no_sender_is_treated_as_current() -> None:
    """Tests call the callbacks themselves; that must not read as stale."""
    assert GuardHost(current=5, sender_generation=None).is_current_result() is True


def test_every_result_callback_asks_before_it_acts() -> None:
    """A guard on three of the four callbacks is a guard on none of them."""
    import ast
    import inspect

    tree = ast.parse(inspect.getsource(controller.RingStatsController))
    callbacks = {
        node.name: node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name.startswith("_on_") and node.name.endswith("_finished")
    }

    assert set(callbacks) == {
        "_on_summary_query_finished",
        "_on_profit_query_finished",
        "_on_hands_query_finished",
        "_on_positions_query_finished",
    }
    for name, node in callbacks.items():
        guards = [
            call
            for call in ast.walk(node)
            if isinstance(call, ast.Call)
            and isinstance(call.func, ast.Attribute)
            and call.func.attr == "is_current_result"
        ]
        assert guards, f"{name} does not check whether its result is still wanted"


def test_position_unknown_blinds_and_invalid_codes_are_preserved() -> None:
    assert controller.position_role("4", 6, "hold", False) == "Unclassified (4)"
    assert controller.position_role("³", 6) == "Unclassified (³)"
    assert controller.position_role("9" * 5000, 6).startswith("Unclassified")
    rows = [("1", None, 6, "hold", False, "EUR", 5), ("1", None, 6, "hold", True, "EUR", 7)]
    stats = controller.RingStatsController._aggregate_positions(
        rows, ["plposition", "n", "position_seats", "position_base", "position_blinds", "currency", "net"])
    assert sum(row["n"] for row in stats.values()) == 2
    assert sum(row["net"] for row in stats.values()) == 12
    assert set(stats) == {"Unclassified (1)", "CO"}
    missing = controller.RingStatsController._aggregate_positions(
        [("S", "EUR", 3)], ["plposition", "currency", "net"])
    assert missing["SB"]["n"] == 1


def test_position_replay_keeps_database_until_refused_close_finishes() -> None:
    from types import MethodType, SimpleNamespace
    from unittest.mock import Mock

    from fpdb_3_legacy.ring_stats import GuiRingPlayerStats

    player = Mock()
    player.close.return_value = False
    host = SimpleNamespace(_position_replayers=[player], _position_database_close_pending=False,
                           _position_database_closed=False, db=Mock())
    host._position_replayer_closed = MethodType(GuiRingPlayerStats._position_replayer_closed, host)
    host.close_owned_database = MethodType(GuiRingPlayerStats.close_owned_database, host)
    host.close_owned_database()
    host.db.disconnect.assert_not_called()
    assert host._position_database_close_pending
    host._position_replayer_closed(player)
    host.db.disconnect.assert_called_once()
