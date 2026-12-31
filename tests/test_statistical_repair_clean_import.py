"""Exercise the coordinator against real imported rows and a clean-import oracle.

The oracle is captured before deliberate corruption. Replay uses the existing
statistics calculator on actions loaded from the database. This test exercises
the coordinator for squeeze only and does not certify a production rederiver.
Use python -m tests.helpers.repair_certification for strict certification.
"""
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.raise_eligibility import hand_decision_timeline
from fpdb_3_legacy.statistical_repair import SQLiteMaintenanceLock, preview
from tests.helpers.analytics_golden import build_config
from tests.helpers.disposable_repair_sql import enable_card_caches, open_disposable_server
from tests.helpers.statistical_repair_harness import repair


class _DisposableServerLock:
    """Test-only lock for the verified, isolated disposable server database."""

    def __init__(self, db, backend):
        self.db = db
        self.backend = backend
        self.held = False

    def __enter__(self):
        cursor = self.db.get_cursor()
        statement = "SELECT pg_try_advisory_lock(91345701)" if self.backend == "postgresql" else (
            "SELECT GET_LOCK('fpdb_disposable_repair_test', 0)"
        )
        cursor.execute(statement)
        if not cursor.fetchone()[0]:
            raise RuntimeError("Disposable test database is already locked")
        self.db.commit()
        self.held = True
        return self

    def assert_held(self, db):
        if db is not self.db or not self.held:
            raise RuntimeError("Disposable test lock is not held")

    def __exit__(self, *_):
        cursor = self.db.get_cursor()
        statement = "SELECT pg_advisory_unlock(91345701)" if self.backend == "postgresql" else (
            "SELECT RELEASE_LOCK('fpdb_disposable_repair_test')"
        )
        cursor.execute(statement)
        self.db.commit()
        self.held = False


def _database(tmp_path, backend, root):
    if backend == "sqlite":
        config = build_config(tmp_path, config_file=root / "HUD_config.xml.example")
        enable_card_caches(config)
        return config, Database(config)
    return open_disposable_server(tmp_path, backend, root)


def _execute(view, statement, params=()):
    cursor = view.get_cursor()
    cursor.execute(statement.replace("?", view.sql.query["placeholder"]), params)  # nosemgrep
    return cursor


def _squeeze_rows(view, hand_id):
    return tuple(_execute(view,
        "SELECT playerId, street0_SqueezeChance, street0_SqueezeDone FROM HandsPlayers "
        "WHERE handId = ? ORDER BY playerId", (hand_id,)
    ).fetchall())


def _can_squeeze(decision):
    return decision.can_raise is True and decision.remaining_stack > decision.to_call and bool(decision.responders)


def _replay_squeeze(hand):
    """Derive supported NLHE squeeze decisions from pre-action betting facts.

    The timeline reconstructs commitments, remaining stacks, reopening and
    responsive opponents. No stored statistical counters enter this calculation.
    """
    if hand.gametype["base"] != "hold" or hand.gametype["limitType"] != "nl":
        raise ValueError("Unsupported squeeze source")
    timeline = hand_decision_timeline(hand)
    if timeline.decisions is None:
        raise ValueError("Incomplete squeeze source: " + str(timeline.unsupported_reason))
    street = hand.actionStreets[1]
    result = {player[1]: [False, False] for player in hand.players}
    opened = called_open = False
    for index, action in enumerate(hand.actions[street]):
        player, kind = action[:2]
        decision = timeline.decisions.get((street, index))
        if decision is None:
            raise ValueError("Missing pre-action facts")
        if kind in {"raises", "bets", "completes"}:
            if not opened:
                opened = True
                continue
            if called_open:
                result[player] = [_can_squeeze(decision), _can_squeeze(decision)]
            break
        if opened:
            if called_open:
                result[player][0] |= _can_squeeze(decision)
            called_open |= kind == "calls"
    return result


def _derived_squeeze(db, config, hand_id):
    hand = hand_factory(hand_id, config, db)
    if hand is None:
        raise ValueError("Missing hand source")
    derived = _replay_squeeze(hand)
    players = _execute(db,
        "SELECT hp.playerId, p.name FROM HandsPlayers hp JOIN Players p ON p.id = hp.playerId "
        "WHERE hp.handId = ? ORDER BY hp.playerId", (hand_id,)
    ).fetchall()
    return tuple((player_id, *derived[name]) for player_id, name in players)


def _cache_rows(view):
    queries = (
        "SELECT gametypeId, playerId, seats, position, tourneyTypeId, styleKey, n, street0_SqueezeChance, "
        "street0_SqueezeDone FROM HudCache ORDER BY gametypeId, playerId, seats, position, tourneyTypeId, styleKey, "
        "n, street0_SqueezeChance, street0_SqueezeDone",
        "SELECT weekId, monthId, gametypeId, tourneyTypeId, playerId, startCards, n, street0_SqueezeChance, "
        "street0_SqueezeDone FROM CardsCache ORDER BY weekId, monthId, gametypeId, tourneyTypeId, playerId, "
        "startCards, n, street0_SqueezeChance, street0_SqueezeDone",
        "SELECT weekId, monthId, gametypeId, tourneyTypeId, playerId, seats, maxPosition, position, n, "
        "street0_SqueezeChance, street0_SqueezeDone FROM PositionsCache ORDER BY weekId, monthId, gametypeId, "
        "tourneyTypeId, playerId, seats, maxPosition, position, n, street0_SqueezeChance, street0_SqueezeDone",
    )
    return tuple(tuple(_execute(view, query).fetchall()) for query in queries)


def _player_rows(view):
    cursor = _execute(view, """
        SELECT gt.siteId, h.siteHandNo, p.name, hp.* FROM HandsPlayers hp
        JOIN Hands h ON h.id = hp.handId JOIN Gametypes gt ON gt.id = h.gametypeId
        JOIN Players p ON p.id = hp.playerId
    """)
    names = [col[0].lower() for col in cursor.description]
    skip = {i for i, name in enumerate(names) if i >= 3 and name in {"id", "handid", "playerid"}}
    rows = {}
    for row in cursor.fetchall():
        key = tuple(row[:3])
        assert key not in rows
        rows[key] = {names[i]: value for i, value in enumerate(row) if i >= 3 and i not in skip}
    return rows




def _same_player_value(field, actual, expected, backend):
    if actual == expected:
        return True
    if field not in {"rakecontributed", "rakedealt", "rakeweighted"} or actual is None or expected is None:
        return False
    from decimal import ROUND_HALF_UP, Decimal

    # MySQL/MariaDB NUMERIC without a scale stores integral values; SQLite
    # stores binary floats. Compare the clean import at the backend's scale.
    expected = Decimal(str(expected))
    if backend in {"mysql84", "mariadb"}:
        expected = expected.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return abs(Decimal(str(actual)) - expected) <= Decimal("0.00000001")


def _user_squeeze_reads(view):
    from fpdb_3_legacy.stats_preflop import squeeze

    reads = {}
    queries = {
        "HudCache": "SELECT p.name, SUM(c.n), SUM(c.street0_SqueezeChance), SUM(c.street0_SqueezeDone) "
                    "FROM HudCache c JOIN Players p ON p.id = c.playerId GROUP BY p.name",
        "CardsCache": "SELECT p.name, SUM(c.n), SUM(c.street0_SqueezeChance), SUM(c.street0_SqueezeDone) "
                      "FROM CardsCache c JOIN Players p ON p.id = c.playerId GROUP BY p.name",
        "PositionsCache": "SELECT p.name, c.position, SUM(c.n), SUM(c.street0_SqueezeChance), "
                          "SUM(c.street0_SqueezeDone) FROM PositionsCache c JOIN Players p ON p.id = c.playerId "
                          "GROUP BY p.name, c.position",
    }
    for table, query in queries.items():
        for row in _execute(view, query).fetchall():
            *key, n, chances, done = row
            rendered = squeeze({0: {"sqz_opp_0": chances, "sqz_0": done}}, 0)
            reads[(table, *key)] = (n, chances, done, rendered)
    return reads

def _clean_reference(tmp_path, root, fixture, backend):
    path = tmp_path / "clean-reference"
    path.mkdir()
    if backend == "sqlite":
        config, db = _database(path, backend, root)
    else:
        config, db = open_disposable_server(path, backend, root, purpose="reference")
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = db
    try:
        db.recreate_tables()
        importer.addImportFile(str(fixture), "PokerStars",
                               source_declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE))
        assert importer.runImport()[0] == 78
        # The caller uses these values only for final assertions.
        return _player_rows(db), _cache_rows(db), _user_squeeze_reads(db)
    finally:
        try:
            if backend != "sqlite":
                db.rollback()
                db.drop_tables()
                db.commit()
        finally:
            importer.close()
            db.disconnect()


@pytest.mark.parametrize("stack,expected", [("0.20", False), ("0.30", False), ("10.00", True)])
def test_annotated_preaction_squeeze_rights(stack, expected):
    from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
    from tests.test_raise_eligibility import _Config
    from tests.test_wave2_preflop import _history

    parser = PokerStars(config=_Config())
    parser.obs = _history(stack, "folds")
    parser.index = 0
    parser.readFile = lambda: True
    hand = parser.processHand(parser.allHandsAsList()[0])
    assert _replay_squeeze(hand)["Big"] == [expected, False]


def _cache_differences(expected, actual):
    from collections import Counter

    differences = {}
    for table, before, after in zip(("HudCache", "CardsCache", "PositionsCache"), expected, actual, strict=True):
        missing, extra = Counter(before) - Counter(after), Counter(after) - Counter(before)
        keys = {row[:-3] for row in (*missing, *extra)}
        if keys:
            differences[table] = keys
    return differences


def _verify_rebuilt_caches(view):
    # Rebuild from player rows within a savepoint. Never consult the clean import.
    before = _cache_rows(view)
    _execute(view, "SAVEPOINT repair_cache_check")
    try:
        view.rebuild_hand_caches(commit=False)
        return not _cache_differences(before, _cache_rows(view))
    finally:
        _execute(view, "ROLLBACK TO SAVEPOINT repair_cache_check")
        _execute(view, "RELEASE SAVEPOINT repair_cache_check")



def _assert_clean_reference(db, tmp_path, root, fixture, original_player_rows, backend):
    reference_players, reference_caches, reference_reads = _clean_reference(tmp_path, root, fixture, backend)
    actual_players = _player_rows(db)
    assert actual_players == original_player_rows
    assert actual_players.keys() == reference_players.keys()
    differences = {
        field for key, fields in actual_players.items() for field, value in fields.items()
        if not _same_player_value(field, value, reference_players[key][field], backend)
    }
    assert not differences, f"Different player fields: {sorted(differences)}"
    assert not _cache_differences(reference_caches, _cache_rows(db))
    assert _user_squeeze_reads(db) == reference_reads


def _assert_bucket_sensitivity(db):
    queries = (
        ("HudCache", "SELECT id, playerId, street0_SqueezeChance FROM HudCache ORDER BY id",
         "UPDATE HudCache SET street0_SqueezeChance = ? WHERE id = ?"),
        ("CardsCache", "SELECT id, playerId, n FROM CardsCache ORDER BY id",
         "UPDATE CardsCache SET n = ? WHERE id = ?"),
        ("PositionsCache", "SELECT id, playerId, street0_SqueezeChance FROM PositionsCache ORDER BY id",
         "UPDATE PositionsCache SET street0_SqueezeChance = ? WHERE id = ?"),
    )
    for table, select, update in queries:
        rows = _execute(db, select).fetchall()
        pair = next((
            (a, b) for a in rows for b in rows
            if a[0] != b[0] and a[1] == b[1] and a[2] is not None and a[2] > 0 and b[2] is not None
        ), None)
        assert pair is not None, f"No movable counter in {table}"
        donor, recipient = pair
        before = _cache_rows(db)
        _execute(db, update, (donor[2] - 1, donor[0]))
        _execute(db, update, (recipient[2] + 1, recipient[0]))
        db.commit()
        try:
            differences = _cache_differences(before, _cache_rows(db))
            assert set(differences) == {table}
            assert len(differences[table]) == 2
            assert not _verify_rebuilt_caches(db)
        finally:
            _execute(db, update, (donor[2], donor[0]))
            _execute(db, update, (recipient[2], recipient[0]))
            db.commit()
        assert not _cache_differences(before, _cache_rows(db))


def _assert_source_sensitivity(db, config):
    candidates = _execute(db, """
        SELECT hp.handId, hp.playerId, a.id, a.actionId, a.amount, a.raiseTo
        FROM HandsPlayers hp
        JOIN HandsActions a ON a.handId = hp.handId AND a.street = 0 AND a.playerId <> hp.playerId
        JOIN Actions act ON act.id = a.actionId
        WHERE hp.street0_SqueezeChance AND NOT hp.street0_SqueezeDone AND act.name = 'calls'
          AND a.actionNo < (SELECT MIN(b.actionNo) FROM HandsActions b
                            WHERE b.handId = hp.handId AND b.playerId = hp.playerId AND b.street = 0)
        ORDER BY hp.handId, a.actionNo
    """).fetchall()
    fold = _execute(db, "SELECT id FROM Actions WHERE name = ?", ("folds",)).fetchone()[0]
    for hand, player, action, original, amount, raise_to in candidates:
        before = dict((p, (chance, done)) for p, chance, done in _derived_squeeze(db, config, hand))
        _execute(db, "UPDATE HandsActions SET actionId = ?, amount = 0, raiseTo = 0 WHERE id = ?", (fold, action))
        db.commit()
        try:
            after = dict((p, (chance, done)) for p, chance, done in _derived_squeeze(db, config, hand))
            changed = before[player] != after[player]
            if changed:
                def assess_changed(view, hand_id, _rule):
                    return "unchanged" if _squeeze_rows(view, hand_id) == _derived_squeeze(db, config, hand_id) else "repairable"

                plan = preview(db, ["squeeze"], [hand], assess=assess_changed)
                assert plan.findings[0].status == "repairable"
        finally:
            _execute(db, "UPDATE HandsActions SET actionId = ?, amount = ?, raiseTo = ? WHERE id = ?",
                     (original, amount, raise_to, action))
            db.commit()
        if changed:
            assert dict((p, (c, d)) for p, c, d in _derived_squeeze(db, config, hand)) == before
            return
    pytest.fail("No source mutation changed the reconstructed squeeze decision")



def _persisted(view):
    return (tuple(_execute(view, "SELECT * FROM HandsPlayers ORDER BY handId, playerId").fetchall()),
            tuple(tuple(_execute(view, query).fetchall()) for query in (
                "SELECT * FROM HudCache ORDER BY id",
                "SELECT * FROM CardsCache ORDER BY id",
                "SELECT * FROM PositionsCache ORDER BY id",
            )),
            tuple(_execute(view, "SELECT name, value FROM AnalyticsMeta ORDER BY name").fetchall()))


@pytest.mark.parametrize("backend", ["sqlite", "postgresql", "mysql84", "mariadb"])
def test_squeeze_repair_matches_clean_import_rows_and_caches(tmp_path, backend):
    root = Path(__file__).resolve().parents[1]
    config, db = _database(tmp_path, backend, root)
    db.recreate_tables()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = db
    fixture = root / "regression-test-files/cash/Stars/Flop/NLHE-6max-USD-0.05-0.10-200911.txt"
    try:
        importer.addImportFile(str(fixture), "PokerStars",
                               source_declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE))
        assert importer.runImport()[0] == 78
        def players(view):
            return tuple(_execute(view,
                "SELECT handId, playerId, street0_SqueezeChance, street0_SqueezeDone, street0VPIChance "
                "FROM HandsPlayers ORDER BY handId, playerId"
            ).fetchall())

        original_player_rows = _player_rows(db)
        clean_players = players(db)
        clean_caches = _cache_rows(db)
        _assert_source_sensitivity(db, config)
        hand, player, _, _, _ = next(row for row in clean_players if row[2:] == (1, 0, 1))
        _execute(db,
            "UPDATE HandsPlayers SET street0_SqueezeChance = ? WHERE handId = ? AND playerId = ?", (False, hand, player)
        )
        db.commit()
        assert players(db) != clean_players

        def assess(view, hand_id, _rule):
            return "unchanged" if _squeeze_rows(view, hand_id) == _derived_squeeze(db, config, hand_id) else "repairable"

        def apply(view, hand_id, _rule):
            for player_id, chance, done in _derived_squeeze(view, config, hand_id):
                _execute(view,
                    "UPDATE HandsPlayers SET street0_SqueezeChance = ?, street0_SqueezeDone = ? "
                    "WHERE handId = ? AND playerId = ?", (chance, done, hand_id, player_id)
                )

        def rebuild(view):
            view.rebuild_hand_caches(commit=False)

        options = dict(
            assess=assess, apply=apply, rebuild_caches=rebuild,
            verify=lambda view, h, rule: assess(view, h, rule) == "unchanged",
            verify_caches=_verify_rebuilt_caches,
            maintenance_lock=SQLiteMaintenanceLock(db) if backend == "sqlite" else _DisposableServerLock(db, backend),
            backup_reference="in-memory-test-oracle",
            verify_backup=lambda ref: ref == "in-memory-test-oracle", confirmed=True,
        )
        plan = preview(db, ["squeeze"], assess=assess)
        assert repair(db, plan, **options) == (("squeeze", hand),)
        assert players(db) == clean_players
        assert not _cache_differences(clean_caches, _cache_rows(db))
        _assert_bucket_sensitivity(db)
        _assert_clean_reference(db, tmp_path, root, fixture, original_player_rows, backend)

        before_second_run = _persisted(db)
        assert not repair(db, preview(db, ["squeeze"], assess=assess), **options)
        db.rollback()
        fresh = Database(config)
        try:
            assert _persisted(fresh) == before_second_run
        finally:
            fresh.disconnect()
    finally:
        try:
            if backend != "sqlite":
                db.rollback()
                db.drop_tables()
                db.commit()
        finally:
            importer.close()
            db.disconnect()
