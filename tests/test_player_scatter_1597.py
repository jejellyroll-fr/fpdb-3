"""Room-scoped scatter aggregates, privacy and Research interaction."""

import csv
import sqlite3
import time
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from fpdb_3_legacy import player_scatter as scatter


class Store:
    backend = 4
    sql = SimpleNamespace(query={"placeholder": "?"})

    def __init__(self, path):
        self.path = path
        self.connection = sqlite3.connect(path)

    def get_cursor(self):
        return self.connection.cursor()

    @contextmanager
    def worker_connection(self):
        connection = sqlite3.connect(self.path)
        try:
            yield connection
        finally:
            connection.close()


@pytest.fixture
def store(tmp_path):
    db = Store(tmp_path / "scatter.db")
    db.connection.executescript("""
        CREATE TABLE Sites(id INTEGER, name TEXT);
        CREATE TABLE Players(id INTEGER, name TEXT, siteId INTEGER, hero BOOLEAN);
        CREATE TABLE Gametypes(id INTEGER, siteId INTEGER, type TEXT, mix TEXT, category TEXT,
            limitType TEXT, currency TEXT, maxSeats INTEGER, ante INTEGER, bigBlind INTEGER);
        CREATE TABLE Hands(id INTEGER, gametypeId INTEGER, tourneyId INTEGER, startTime TEXT);
        CREATE TABLE HandsPlayers(handId INTEGER, playerId INTEGER, totalProfit INTEGER,
            street0VPIChance BOOLEAN, street0VPI BOOLEAN, street0AggrChance BOOLEAN, street0Aggr BOOLEAN);
        INSERT INTO Sites VALUES (1,'Room A'), (2,'Room B');
        INSERT INTO Players VALUES (11,'same',1,1), (12,'same',2,0), (13,'unknown',1,0);
        INSERT INTO Gametypes VALUES
            (1,1,'ring','none','holdem','nl','USD',6,0,100),
            (2,2,'ring','none','holdem','nl','USD',6,0,200),
            (3,1,'tour','none','holdem','nl','USD',6,0,100),
            (4,1,'ring','none','holdem','nl','EUR',6,0,100),
            (5,1,'ring','horse','holdem','nl','USD',6,0,100);
        INSERT INTO Hands VALUES
            (1,1,NULL,'2020-01-01 10:00:00'), (2,1,NULL,'2020-01-02 10:00:00'),
            (3,2,NULL,'2020-01-01 10:00:00'), (4,3,7,'2020-01-01 10:00:00'),
            (5,4,NULL,'2020-01-01 10:00:00'), (6,5,NULL,'2020-01-01 10:00:00'),
            (7,1,NULL,'2020-01-03 10:00:00');
        INSERT INTO HandsPlayers VALUES
            (1,11,100,1,1,1,1), (2,11,-200,1,0,1,0), (3,12,0,1,0,1,0),
            (4,11,999,1,1,1,1), (5,11,999,1,1,1,1), (6,11,999,1,1,1,1),
            (7,13,NULL,NULL,NULL,NULL,NULL);
    """)
    yield db
    db.connection.close()


def scope(**changes):
    return scatter.ScatterScope("holdem", "nl", "USD", datetime(2020, 1, 3).date(),
                                min_hands=0, min_opportunities=0, **changes)


def test_points_match_hand_counted_population_and_drill(store):
    points = {p.key: p for p in scatter.player_points(store, scope())}
    assert set(points) == {(1, 11), (2, 12), (1, 13)}
    a, b, unknown = points[(1, 11)], points[(2, 12)], points[(1, 13)]
    assert (a.hands, a.vpip, a.pfr, a.bb100, a.hero) == (2, 50, 50, -50, True)
    assert (b.hands, b.vpip, b.bb100, b.hero) == (1, 0, 0, False)
    assert unknown.vpip is None and unknown.bb100 is None
    assert scatter.source_hands(store, scope(), a.key, limit=1) == [1]
    assert scatter.source_hands(store, scope(), a.key, offset=1, limit=1) == [2]
    assert scatter.source_hands(store, scope(), b.key) == [3]
    assert scatter.rectangle(list(points.values()), scope(), "vpip", "bb100", (0, 50, -50, 0)) == {a.key, b.key}
    assert not unknown.eligible(scope(), "vpip", "bb100")
    assert not a.eligible(scatter.ScatterScope("holdem", "nl", "USD", scope().through, min_hands=3), "vpip", "bb100")
    assert len(scatter.available_games(store)) == 2


def test_export_contains_no_names_ids_sites_or_notes(store, tmp_path):
    points = scatter.player_points(store, scope())
    path = tmp_path / "anonymous.csv"
    scatter.export_anonymous(path, points[:2], "vpip", "bb100")
    text = path.read_text()
    assert all(value not in text for value in ("same", "Room A", "Room B", "unknown", "11", "12"))
    rows = list(csv.reader(text.splitlines()))
    assert rows[0] == ["anonymous_player", "vpip", "bb100", "hands", "x_opportunities", "y_opportunities"]
    assert {row[0] for row in rows[1:]} == {"Player 1", "Player 2"}


def test_scope_and_cancel(store):
    today = datetime.now(UTC).date()
    with pytest.raises(ValueError):
        scatter.ScatterScope("holdem", "nl", "USD", today).bounds()
    with pytest.raises(ValueError):
        scatter.ScatterScope("holdem", "fl", "USD", today - timedelta(days=1)).bounds()
    with pytest.raises(InterruptedError):
        scatter.player_points(store, scope(), lambda: True)
    with pytest.raises(ValueError):
        scatter.source_hands(store, scope(), (1, 11), limit=0)


def test_duplicate_hand_player_is_rejected(store):
    store.connection.execute("INSERT INTO HandsPlayers VALUES (1,11,100,1,1,1,1)")
    with pytest.raises(ValueError, match="Duplicate hand/player"):
        scatter.player_points(store, scope())
    assert scatter.source_hands(store, scope(), (1, 11)) == [1, 2]


def test_ten_thousand_players_render_input_without_duplicate_hands(store):
    store.connection.executemany("INSERT INTO Players VALUES (?, ?, 1, 0)", ((n + 100, f"p{n}") for n in range(10000)))
    store.connection.executemany("INSERT INTO HandsPlayers VALUES (1, ?, -100, 1, 0, 1, 0)",
                                 ((n + 100,) for n in range(10000)))
    start = time.perf_counter()
    points = scatter.player_points(store, scope())
    elapsed = time.perf_counter() - start
    assert len(points) == 10003
    assert len({p.key for p in points}) == len(points)
    assert elapsed >= 0  # Record timing without a machine-dependent pass threshold.


@pytest.mark.qt
def test_dialog_selection_paging_and_settings(store, qtbot, tmp_path):
    from PySide6.QtCore import QDate, QSettings, Qt

    from fpdb_3_legacy.player_scatter_dialog import PlayerScatterDialog

    opened = []
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    dialog = PlayerScatterDialog(store, opened.append, settings=settings)
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.clear_button.click()
    assert dialog.model.rowCount() == 0
    qtbot.waitUntil(lambda: dialog.game.count() > 0)
    dialog.through.setDate(QDate(2020, 1, 3))
    dialog.min_hands.setValue(0)
    dialog.min_opportunities.setValue(0)
    index = next(i for i in range(dialog.game.count()) if dialog.game.itemData(i)[2] == "USD")
    dialog.game.setCurrentIndex(index)
    dialog.run()
    qtbot.waitUntil(lambda: len(dialog.points) == 2, timeout=10000)
    if dialog.plot is not None:
        assert {point.data() for point in dialog.plot.dots.points()} == {p.key for p in dialog.points}
    dialog.select_rectangle((0, 0, 0, 0))
    assert dialog.model.rowCount() == 1
    qtbot.waitUntil(lambda: len(dialog.hand_ids) == 1, timeout=10000)
    dialog._open_selected()
    assert opened == [[3]]
    dialog.clear_button.click()
    assert dialog.model.rowCount() == 2
    dialog.table.setFocus()
    qtbot.keyClick(dialog.table, Qt.Key.Key_Down)
    dialog.save_settings()
    assert settings.value("layout")
    dialog.run()
    dialog.x_axis.setCurrentIndex(dialog.x_axis.findData("pfr"))
    qtbot.waitUntil(lambda: not dialog.jobs, timeout=10000)
    assert not dialog.points and not dialog.export_button.isEnabled()
    dialog.stop()
    restored = PlayerScatterDialog(store, opened.append, settings=settings)
    qtbot.addWidget(restored)
    qtbot.waitUntil(lambda: restored.game.count() > 0, timeout=10000)
    assert restored.through.date() == QDate(2020, 1, 3)
    assert restored.x_axis.currentData() == "vpip"
    assert restored.min_hands.value() == 0
    restored.stop()


def test_imported_native_hand_counters(importer, fresh_db):
    from tests.helpers import analytics_golden as golden

    importer.addImportFile(str(next(iter(golden.golden_files()))), "PokerStars")
    assert importer.runImport()[0] > 0
    game = next(g for g in scatter.available_games(fresh_db) if g[0] == "holdem")
    scope = scatter.ScatterScope(game[0], game[1], game[2], datetime.now(UTC).date() - timedelta(days=1),
                                 min_hands=0, min_opportunities=0, max_seats=game[3], ante=game[4])
    points = scatter.player_points(fresh_db, scope)
    assert points
    cursor = fresh_db.get_cursor()
    for point in points:
        hands = scatter.source_hands(fresh_db, scope, point.key)
        assert len(hands) == len(set(hands)) == point.hands
        marks = ",".join("?" for _ in hands)
        cursor.execute("SELECT HP.street0VPIChance, HP.street0VPI, HP.totalProfit, G.bigBlind "
                       "FROM HandsPlayers HP JOIN Hands H ON H.id = HP.handId "
                       "JOIN Gametypes G ON G.id = H.gametypeId "
                       f"WHERE HP.playerId = ? AND HP.handId IN ({marks})", (point.player_id, *hands))
        rows = cursor.fetchall()
        opportunities = sum(bool(row[0]) for row in rows)
        assert point.vpip_opportunities == opportunities
        if opportunities:
            assert point.vpip == pytest.approx(100 * sum(bool(row[0] and row[1]) for row in rows) / opportunities)
        if all(row[2] is not None and row[3] and row[3] > 0 for row in rows):
            assert point.bb100 == pytest.approx(100 * sum(row[2] / row[3] for row in rows) / len(rows))


@pytest.mark.qt
def test_plot_ten_thousand_points(store, qtbot, tmp_path):
    import tracemalloc

    from PySide6.QtCore import QSettings

    from fpdb_3_legacy.player_scatter_dialog import PlayerScatterDialog

    dialog = PlayerScatterDialog(store, lambda _ids: None,
                                 settings=QSettings(str(tmp_path / "bench.ini"), QSettings.Format.IniFormat))
    qtbot.addWidget(dialog)
    qtbot.waitUntil(lambda: dialog.game.count() > 0)
    if dialog.plot is None:
        dialog.stop()
        pytest.skip("pyqtgraph is not installed")
    dialog.min_hands.setValue(0)
    dialog.min_opportunities.setValue(0)
    dialog.scope = scope()
    dialog.axis_x, dialog.axis_y = "vpip", "bb100"
    points = [scatter.PlayerPoint(1, i, "room", str(i), False, 50, 50, 50,
                                  i % 101, i % 51, float(i % 201 - 100)) for i in range(10000)]
    tracemalloc.start()
    start = time.perf_counter()
    dialog.show()
    dialog._points_loaded(points)
    qtbot.wait(20)
    elapsed = time.perf_counter() - start
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    print(f"10k scatter render: {elapsed:.3f}s, Python peak {peak / 1024**2:.1f} MiB")
    assert dialog.model.rowCount() == 10000
    assert len(dialog.plot.dots.points()) == 10000
    dialog.stop()
