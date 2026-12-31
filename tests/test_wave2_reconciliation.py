"""Independent decision comparisons and a disposable SQLite consumer check."""

import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest

from tools.corpus.wave2_reconciliation import (
    CacheCounts,
    Counts,
    DecisionKey,
    Evidence,
    HandFlags,
    Layer,
    State,
    aggregate,
    compare_hand_flags,
    first_difference,
    project_cache_counts,
    project_hand_flags,
    read_cache_counts,
    read_hand_flags,
    read_source_actions,
    reconcile,
    reconcile_layers,
    summarize,
)


def test_partial_sqlite_schema_and_batched_selections():
    """Only requested columns may be required, in caller order across batches."""
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript("""
            CREATE TABLE Sites (id INTEGER, name TEXT);
            CREATE TABLE Gametypes (id INTEGER, siteId INTEGER, category TEXT, limitType TEXT);
            CREATE TABLE Hands (id INTEGER, siteHandNo TEXT, gametypeId INTEGER);
            CREATE TABLE HandsPlayers (handId INTEGER, seatNo INTEGER,
                raiseFirstInChance INTEGER, raisedFirstIn INTEGER,
                street0_FoldTo3BChance INTEGER, street0_FoldTo3BDone INTEGER);
            CREATE TABLE HudCache (playerId INTEGER, gametypeId INTEGER, position TEXT,
                raiseFirstInChance INTEGER, raisedFirstIn INTEGER,
                street0_FoldTo3BChance INTEGER, street0_FoldTo3BDone INTEGER);
            CREATE TABLE PositionsCache (playerId INTEGER, gametypeId INTEGER, position TEXT,
                raiseFirstInChance INTEGER, raisedFirstIn INTEGER,
                street0_FoldTo3BChance INTEGER, street0_FoldTo3BDone INTEGER);
            INSERT INTO Sites VALUES (1, 'Stars');
            INSERT INTO Gametypes VALUES (1, 1, 'holdem', 'nl');
        """)
        db.executemany("INSERT INTO Hands VALUES (?, ?, 1)", [(i, str(i)) for i in range(1, 71)])
        db.executemany("INSERT INTO HandsPlayers VALUES (?, 2, 1, ?, 1, NULL)",
                       [(i, i % 2) for i in range(1, 71)])
        for insert in ("INSERT INTO HudCache VALUES (?, ?, '0', 2, 1, 3, NULL)",
                       "INSERT INTO PositionsCache VALUES (?, ?, '0', 2, 1, 3, NULL)"):
            db.executemany(insert, [(i, i) for i in range(1, 71)])

        ids = tuple(range(70, 0, -1))
        stats = ("fold_to_3bet", "rfi")
        flags = read_hand_flags(
            db.cursor(), hands=(*map(str, ids), "' OR 1=1 --"), room="Stars",
            variant="NLHE", statistics=stats, rule_version="1",
        )
        assert flags == {
            ("Stars", str(i), "NLHE", 2, stat, "1"): value
            for i in ids for stat, value in (
                ("fold_to_3bet", HandFlags(True, None)), ("rfi", HandFlags(True, bool(i % 2))),
            )
        }
        for table, by_position in (("HudCache", False), ("PositionsCache", True)):
            counts = read_cache_counts(
                db.cursor(), table=table, player_ids=ids, game_ids=ids, statistics=stats,
                rule_version="1", by_position=by_position,
            )
            assert counts == {
                (i, i, "0" if by_position else None, stat, "1"): value
                for i in ids for stat, value in (
                    ("fold_to_3bet", CacheCounts(3, None)), ("rfi", CacheCounts(2, 1)),
                )
            }
        with pytest.raises(sqlite3.OperationalError, match="no such column"):
            read_cache_counts(db.cursor(), table="PositionsCache", player_ids=(1,), game_ids=(1,),
                              statistics=("open_limp",), rule_version="1", by_position=True)
        with pytest.raises(ValueError, match="unsupported stored statistic"):
            read_hand_flags(db.cursor(), hands=("1",), room="Stars", variant="NLHE",
                            statistics=("rfi; DROP TABLE Hands",), rule_version="1")


def _row(action, *, room="Stars", seat=2, state=State.ELIGIBLE, done=False, **facts):
    key = DecisionKey(room, "99000000005", "NLHE", seat, 0, action, "opener_4bet", "v1")
    return Evidence(key, {"state": state, "done": done, "version": "v1", **facts})


def test_compensating_swap_is_detected_before_aggregation():
    expected = [_row(4, done=True), _row(8, done=False)]
    actual = [_row(4, done=False), _row(8, done=True)]
    assert aggregate(expected, grain="decision") == aggregate(actual, grain="decision")
    differences = reconcile(expected, actual, fields=["state", "done"])
    assert [(d.key.action_no, d.field) for d in differences] == [(4, "done"), (8, "done")]
    assert first_difference(expected, actual, fields=["done"]).key.action_no == 4


def test_source_wager_version_and_missing_information_are_distinct():
    expected = [_row(4, facing_actor=3, facing_action=3, version="v2", stack=100)]
    actual = [_row(4, facing_actor=4, facing_action=3, version="v1", stack=None)]
    differences = reconcile(expected, actual, fields=["facing_actor", "facing_action", "version", "stack"])
    assert {d.field for d in differences} == {"facing_actor", "version", "stack"}
    unknown = _row(4, state=State.UNKNOWN, done=None)
    zero = _row(4, state=State.EXCLUDED, done=False)
    assert {d.field for d in reconcile([unknown], [zero], fields=["state", "done"])} == {"state", "done"}
    assert reconcile([unknown], [unknown], fields=["missing"])[0].actual == {"availability": "missing"}


def test_site_seat_action_and_duplicates_do_not_join():
    expected = [_row(4), _row(8), _row(4, room="GG")]
    actual = [_row(4), _row(4), _row(8, seat=3), _row(4, room="GG")]
    differences = reconcile(expected, actual, fields=["done"])
    assert {d.field for d in differences} == {"duplicate_actual", "decision"}
    assert {d.key.action_no for d in differences if d.field == "decision"} == {8}
    with pytest.raises(ValueError, match="duplicate"):
        aggregate(actual, grain="hand")


def test_hand_and_decision_grains_preserve_unknowns():
    rows = [_row(4, done=True), _row(8, done=False)]
    decision = next(iter(aggregate(rows, grain="decision").values()))
    hand = next(iter(aggregate(rows, grain="hand").values()))
    assert decision == Counts(1, 2, 0, 0, 0)
    assert hand == Counts(1, 1, 0, 0, 0)
    unavailable = _row(9, state=State.UNKNOWN, done=None)
    partial = next(iter(aggregate([*rows, unavailable], grain="hand").values()))
    assert partial.unknown == 1
    assert partial.rate is None
    assert next(iter(aggregate([unavailable], grain="decision").values())).rate is None
    assert next(iter(aggregate([_row(4)], grain="decision").values())).rate == 0
    with pytest.raises(ValueError, match="unavailable"):
        aggregate([_row(9, state=State.UNKNOWN, done=False)], grain="decision")


def test_summary_keeps_room_variant_position_and_statistic():
    rows = [_row(4, done=True, position="BTN"), _row(8, position="BTN"), _row(4, room="GG", position="BTN")]
    summary = summarize(rows, grain="decision")
    assert summary[("Stars", "NLHE", "BTN", "opener_4bet", "v1")] == Counts(1, 2, 0, 0, 0)
    assert summary[("GG", "NLHE", "BTN", "opener_4bet", "v1")] == Counts(0, 1, 0, 0, 0)
    with pytest.raises(ValueError, match="position"):
        summarize([_row(4, position="BTN"), _row(8, position="SB")], grain="hand")


def test_different_rule_versions_never_merge():
    first = _row(4, done=True, position="BTN")
    second = replace(first, key=replace(first.key, rule_version="v2"))
    assert {d.field for d in reconcile([first], [second], fields=["done"])} == {"decision"}
    assert len(aggregate([first, second], grain="hand")) == 2
    assert len(summarize([first, second], grain="hand")) == 2


def _synthetic_hand(number, stack):
    all_in = " and is all-in" if stack == "1" else ""
    return f"""PokerStars Game #{number}: Hold\u0027em No Limit ($0.05/$0.10 USD) - 2009/11/25 6:21:05 ET
Table \u0027Wave 2\u0027 6-max Seat #2 is the button
Seat 1: Co ($10 in chips)
Seat 2: Btn ($10 in chips)
Seat 3: Small ($10 in chips)
Seat 4: Big (${stack} in chips)
Small: posts small blind $0.05
Big: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Btn [4c 8h]
Co: folds
Btn: raises $0.20 to $0.30
Small: folds
Big: raises $0.70 to $1{all_in}
Btn: folds
Uncalled bet ($0.70) returned to Big
Big collected $0.65 from pot
*** SUMMARY ***
Total pot $0.65 | Rake $0
Seat 1: Co folded before Flop
Seat 2: Btn folded before Flop
Seat 3: Small folded before Flop
Seat 4: Big collected ($0.65)
"""


def _assert_source_projections(database):
    # The source decisions are labelled from the two histories above.
    # In both hands Btn folds to Big's raise. Only the deep Big can
    # respond to a further raise. The second decision is source action 7.
    source = [
        Evidence(DecisionKey("PokerStars", hand, "NLHE", 2, "preflop", 7, stat, "1"),
                 {"state": state, "done": done})
        for hand, stat, state, done in (
            ("99000000005", "opener_4bet", State.EXCLUDED, False),
            ("99000000015", "opener_4bet", State.ELIGIBLE, False),
            ("99000000005", "fold_to_3bet", State.ELIGIBLE, True),
            ("99000000015", "fold_to_3bet", State.ELIGIBLE, True),
        )
    ]
    observed = read_hand_flags(
        database.get_cursor(), hands=("99000000005", "99000000015"),
        room="PokerStars", site_name="PokerStars.COM", variant="NLHE",
        statistics=("opener_4bet", "fold_to_3bet"),
        rule_version="1",
    )
    observed = {key: value for key, value in observed.items() if key[3] == 2}
    assert compare_hand_flags(project_hand_flags(source), observed) == []
    selected = read_hand_flags(
        database.get_cursor(), hands=(*map(str, range(32)), "99000000005", "99000000015", "' OR 1=1 --"),
        room="PokerStars", site_name="PokerStars.COM", variant="NLHE",
        statistics=("opener_4bet", "fold_to_3bet"), rule_version="1",
    )
    assert {key: value for key, value in selected.items() if key[3] == 2} == observed
    cursor = database.get_cursor()
    cursor.execute(
        "SELECT h.siteHandNo, hp.playerId, h.gametypeId, hp.position "
        "FROM HandsPlayers hp JOIN Hands h ON h.id=hp.handId WHERE hp.seatNo=2"
    )
    identities = {
        ("PokerStars", str(hand), "NLHE", 2): (player, game, position)
        for hand, player, game, position in cursor.fetchall()
    }
    # FPDB stores the button as position code 0 in this fixture.
    assert {identity[2] for identity in identities.values()} == {"0"}
    player_ids = {identity[0] for identity in identities.values()}
    game_ids = {identity[1] for identity in identities.values()}
    for table, by_position in (("HudCache", False), ("PositionsCache", True)):
        expected_cache = project_cache_counts(project_hand_flags(source), identities, by_position=by_position)
        actual_cache = read_cache_counts(
            database.get_cursor(), table=table, player_ids=player_ids, game_ids=game_ids,
            statistics=("opener_4bet", "fold_to_3bet"), rule_version="1",
            by_position=by_position,
        )
        assert actual_cache == expected_cache
        batched_cache = read_cache_counts(
            database.get_cursor(), table=table, player_ids=(*range(100, 133), *player_ids),
            game_ids=(*range(100, 133), *game_ids), statistics=("opener_4bet", "fold_to_3bet"),
            rule_version="1", by_position=by_position,
        )
        assert batched_cache == expected_cache
    cursor.execute("SELECT MAX(id) FROM Hands WHERE siteHandNo IN (?, ?)", ("99000000005", "99000000015"))
    last_hand = cursor.fetchone()[0]
    _assert_source_actions(database, last_hand)
    hud = database.get_stats_from_hand(last_hand, num_seats=4)
    assert len(player_ids) == 1
    player = hud[next(iter(player_ids))]
    assert tuple(player[k] for k in ("fb_opp_0", "fb_0", "f3b_opp_0", "f3b_0")) == (1, 0, 2, 2)


def _assert_source_actions(database, hand_id):
    # Independently annotated voluntary actions. Amounts are cents to call.
    # Forced posts occupy source numbers 1 and 2, but are not decisions.
    source = [
        Evidence(DecisionKey("PokerStars", "99000000015", "NLHE", seat, "preflop", number, "source_action", "1"),
                 {"action": action, "facing_action": facing, "facing_amount": amount, "to_call": due})
        for number, seat, action, facing, amount, due in (
            (3, 1, "folds", None, 0, 10),
            (4, 2, "raises", None, 0, 10),
            (5, 3, "folds", "raises", 25, 25),
            (6, 4, "raises", "raises", 20, 20),
            (7, 2, "folds", "raises", 70, 70),
        )
    ]
    layers = [
        Layer(table, read_source_actions(
            database.get_cursor(), table=table, hand_id=hand_id, room="PokerStars",
            site_name="PokerStars.COM", hand="99000000015", variant="NLHE", rule_version="1",
        ), fields)
        for table, fields in (
            ("HandsActions", ("action", "facing_action", "facing_amount")),
            ("HandsSituations", ("facing_action", "facing_amount", "to_call")),
        )
    ]
    assert not reconcile_layers(source, layers)


def _assert_stale_cache_detected(database, check):
    cursor = database.get_cursor()
    cursor.execute(
        "UPDATE HudCache SET street0_FoldTo3BDone = 0 "
        "WHERE playerId = (SELECT id FROM Players WHERE name = ?)", ("Btn",)
    )
    assert cursor.rowcount > 0
    try:
        with pytest.raises(AssertionError):
            check()
    finally:
        database.rollback()


def test_sqlite_hand_flags_and_hud_match_independent_paired_expectations(tmp_path):
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.Importer import Importer
    from tests.helpers import analytics_golden as golden
    from tests.helpers.declared_history import add_declared_fixture

    example = Path(__file__).resolve().parents[1] / "HUD_config.xml.example"
    config = golden.build_config(tmp_path, config_file=example)
    settings = config.get_import_parameters()
    settings["cacheSessions"] = True
    config.get_import_parameters = lambda: settings
    database = Database(config)
    database.recreate_tables()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database.disconnect()
    importer.database = database
    try:
        # Only the opponent stack differs. The opener folds in both cases.
        expected = {"99000000005": (0, 0, 1, 1), "99000000015": (1, 0, 1, 1)}
        for number, stack in (("99000000005", "1"), ("99000000015", "10")):
            path = tmp_path / f"synthetic-{number}.txt"
            path.write_text(_synthetic_hand(number, stack), encoding="utf-8")
            assert add_declared_fixture(importer, path, "PokerStars", "PokerStars.COM")
            assert importer.runImport()[0] == 1

        def check():
            _assert_source_projections(database)
            cursor = database.get_cursor()
            cursor.execute(
                """SELECT h.siteHandNo, hp.street0_4BChance, hp.street0_4BDone,
                          hp.street0_FoldTo3BChance, hp.street0_FoldTo3BDone
                   FROM HandsPlayers hp JOIN Hands h ON h.id = hp.handId
                   JOIN Players p ON p.id = hp.playerId WHERE p.name = ?""",
                ("Btn",),
            )
            assert {str(row[0]): tuple(row[1:]) for row in cursor.fetchall()} == expected
            cursor.execute(
                """SELECT sum(hc.street0_4BChance), sum(hc.street0_4BDone),
                          sum(hc.street0_FoldTo3BChance), sum(hc.street0_FoldTo3BDone)
                   FROM HudCache hc JOIN Players p ON p.id = hc.playerId WHERE p.name = ?""",
                ("Btn",),
            )
            assert tuple(cursor.fetchone()) == (1, 0, 2, 2)

        check()
        # A stale cache is detected even though the hand flags are unchanged.
        _assert_stale_cache_detected(database, check)
        check()
        # A compensated swap leaves the HUD total unchanged. The per-hand
        # comparison must still identify the wrong source hand.
        cursor = database.get_cursor()
        cursor.execute(
            """UPDATE HandsPlayers SET street0_4BChance = NOT street0_4BChance
               WHERE playerId = (SELECT id FROM Players WHERE name = ?)
                 AND handId IN (SELECT id FROM Hands WHERE siteHandNo IN (?, ?))""",
            ("Btn", "99000000005", "99000000015"),
        )
        try:
            with pytest.raises(AssertionError):
                check()
        finally:
            database.rollback()
        check()
        database.rebuild_cache(None, None, "HudCache")
        check()
    finally:
        importer.database = None
        importer.close()
        database.disconnect()


def test_evidence_key_keeps_global_action_number():
    original = _row(12, street_index=2)
    wrong = replace(original, key=replace(original.key, source_action=2))
    assert {d.field for d in reconcile([original], [wrong], fields=["street_index"])} == {"decision"}


def test_conflicting_duplicates_report_the_conflicting_fact():
    first = _row(4, done=False)
    duplicate = _row(4, done=True)
    differences = reconcile([first], [first, duplicate], fields=["done"])
    assert {(d.field, d.expected, d.actual) for d in differences} == {
        ("duplicate_actual", False, True), ("duplicate_actual_done", False, True)
    }


def test_cli_does_not_export_identifiers_or_facts(tmp_path, monkeypatch, capsys):
    import json

    from tools.corpus.wave2_reconciliation import main

    key = {"room": "private-room", "hand": "private-hand", "variant": "NLHE", "seat": 2,
           "street": 0, "action_no": 1, "statistic": "rfi", "rule_version": "v1"}
    first, second = tmp_path / "expected.json", tmp_path / "actual.json"
    first.write_text(json.dumps([{"key": key, "facts": {"done": "private-value"}}]))
    second.write_text(json.dumps([{"key": key, "facts": {"done": False}}]))
    monkeypatch.setattr("sys.argv", ["reconcile", str(first), str(second), "--field", "done"])
    assert main() == 1
    output = capsys.readouterr().out
    assert "private" not in output
    assert json.loads(output) == [{"decision": 1, "field": "done"}]


def test_difference_order_is_stable_across_variants_and_versions():
    first = _row(4, done=True)
    second = replace(first, key=replace(first.key, variant="PLO4", rule_version="v2"))
    third = replace(first, key=replace(first.key, rule_version="v2"))
    rows = [first, second, third]
    forward = reconcile(rows, [], fields=["done"])
    backward = reconcile(list(reversed(rows)), [], fields=["done"])
    assert [d.key for d in forward] == [d.key for d in backward]


def test_first_difference_uses_explicit_source_chronology_and_layer():
    later = replace(_row(4), key=replace(_row(4).key, hand="100"))
    earlier = replace(_row(8), key=replace(_row(8).key, hand="900"))
    order = {("Stars", "900"): 1, ("Stars", "100"): 2}
    first = first_difference([later, earlier], [], fields=["done"], hand_order=order, layer="persisted")
    assert first.key.hand == "900"
    assert first.layer == "persisted"
    with pytest.raises(ValueError, match="chronology"):
        first_difference([later, earlier], [], fields=["done"])
    with pytest.raises(ValueError, match="chronology"):
        reconcile([later, earlier], [], fields=["done"], hand_order={("Stars", "900"): 1})


def test_each_wager_fact_is_compared_without_changing_decision_identity():
    facts = {"wager_id": "w1", "observed_response": "fold", "eligible_actions": ("fold",), "reason": "limited"}
    expected = _row(4, **facts)
    actual = _row(4, **{**facts, "wager_id": "w2", "observed_response": "call", "eligible_actions": ("call",),
                        "reason": "other"})
    differences = reconcile([expected], [actual], fields=facts, layer="facts")
    assert {d.field for d in differences} == set(facts)
    assert {d.layer for d in differences} == {"facts"}


def test_missing_current_event_interleaved_actors_and_two_turns():
    first = _row(4, done=True, facing_actor=3)
    other = _row(5, seat=3, done=False, facing_actor=2)
    second = _row(8, done=False, facing_actor=4)
    neighbour = _row(9, seat=4, done=False, facing_actor=2)
    source = [first, other, second, neighbour]
    missing = [first, other, neighbour]
    assert [(d.key, d.field) for d in reconcile(source, missing, fields=("done",))] == [
        (second.key, "decision")
    ]
    swapped = [first, replace(other, facts={**other.facts, "facing_actor": 4}), second, neighbour]
    assert [(d.key, d.field) for d in reconcile(source, swapped, fields=("facing_actor",))] == [
        (other.key, "facing_actor")
    ]
    assert reconcile([neighbour], [neighbour], fields=("done",)) == []


def test_first_failing_layer_and_downstream_are_reported():
    first, second = _row(4, done=True), _row(8, done=False)
    wrong = replace(first, facts={**first.facts, "done": False})
    findings = reconcile_layers(
        [first, second],
        [Layer("parser", [first, second], ("done",)),
         Layer("derived", [wrong, second], ("done",)),
         Layer("situations", [wrong, second], ("done",))],
    )
    assert len(findings) == 1
    finding = findings[0]
    assert (finding.key, finding.field, finding.first_layer) == (first.key, "done", "derived")
    assert (finding.expected, finding.observed, finding.cause) == (True, False, "fact mismatch")
    assert finding.downstream == ("situations",)
    with pytest.raises(ValueError, match="duplicate layer"):
        reconcile_layers([first], [Layer("parser", [first], ("done",)), Layer("parser", [first], ("done",))])


def test_conflicting_duplicates_are_order_independent():
    first, second = _row(4, done=False), _row(4, done=True)
    assert reconcile([first], [first, second], fields=("done",)) == reconcile(
        [first], [second, first], fields=("done",)
    )


def test_future_card_change_is_not_a_source_decision_fact():
    before = _row(4, done=True, facing_actor=3, future_card="As")
    after = replace(before, facts={**before.facts, "future_card": "Kd"})
    assert reconcile([before], [after], fields=("state", "done", "facing_actor")) == []
    changed = replace(after, facts={**after.facts, "facing_actor": 4})
    assert [d.field for d in reconcile([before], [changed], fields=("state", "done", "facing_actor"))] == [
        "facing_actor"
    ]


def test_stable_redaction_does_not_export_private_values():
    from tools.corpus.wave2_reconciliation import _decision_alias, _safe_field, _safe_value

    key = _row(4).key
    secret = b"x" * 32
    assert _decision_alias(key, secret) == _decision_alias(key, secret)
    assert _decision_alias(key, secret) != _decision_alias(key, b"y" * 32)
    assert _decision_alias(key, secret) != _decision_alias(replace(key, source_action=5), secret)
    assert _safe_value("reason", "private person") == "redacted"
    assert _safe_value("facing_actor", 3) == 3
    assert _safe_field("private person") == "other"


def test_known_hand_flags_survive_another_unavailable_decision():
    known = _row(80, state=State.ELIGIBLE, done=True)
    unknown = _row(81, state=State.UNKNOWN, done=None)
    flags = list(project_hand_flags([known, unknown]).values())
    assert len(flags) == 1
    assert flags[0].chance is True and flags[0].done is True
