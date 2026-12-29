"""Independent native A-5 decision ledger for the two pinned historical hands.

The expectations come from the source action sequences, not the classifiers.
These historical samples do not establish current room betting rights.
"""

import hashlib
import shutil
import tempfile
from dataclasses import replace
from pathlib import Path

import pytest
from defusedxml import ElementTree as ET

from fpdb_3_legacy import Configuration
from fpdb_3_legacy.draw_advantage import fold_vs_pat
from fpdb_3_legacy.draw_response_advantage import classify_raise_pat_vs_draw
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.KingsClubToFpdb import KingsClub
from fpdb_3_legacy.MergeToFpdb import Merge
from fpdb_3_legacy.player_situations import decision_contexts
from fpdb_3_legacy.research_draw_advantage import (
    DRAW_METRICS,
    analyze_draw_advantage_hands,
    run_draw_advantage_research,
)

ROOT = Path(__file__).resolve().parents[1]
KINGS = ROOT / "regression-test-files/cash/KingsClub/Draw/A5-3-Draw-Limit-USD-44-88-202010.txt"
MERGE = ROOT / "regression-test-files/cash/Merge/Draw/A5-3-Draw-Limit-USD-0.50-1-201105.Sample.txt"
SOURCES = (
    (KingsClub, KINGS, 37581342, "4d273633337489bb4d243793509499bbcd0ca2918fb679eb33a8bbf2967fd77d"),
    (Merge, MERGE, 3399761133, "fbb2d1b34c9a67d544544785d001d7fc9133dc48d79bd1b8e4adc2c02ead92be"),
)


def _hand(parser, path):
    # Use the shipped template in a disposable location, never the runtime config.
    with tempfile.TemporaryDirectory(prefix="wave10-native-config-") as temporary:
        config_path = Path(temporary) / "HUD_config.xml"
        shutil.copyfile(ROOT / "HUD_config.xml.example", config_path)
        config = Configuration.Config(file=str(config_path))
        (hand,) = parser(config=config, in_path=str(path), autostart=True).getProcessedHands()
    hand.stats.getStats(hand)
    return hand


def _contexts(hand):
    return {c.action_no: c for c in decision_contexts(hand, hand.stats.getHandsPlayers(), hand.stats.getHandsActions())}


def _source_digest(path):
    # Git may check out these text fixtures with CRLF on Windows.
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def test_native_source_digest_is_independent_of_checkout_line_endings(tmp_path):
    lf = tmp_path / "lf.txt"
    crlf = tmp_path / "crlf.txt"
    lf.write_bytes(b"first line\nsecond line\n")
    crlf.write_bytes(b"first line\r\nsecond line\r\n")
    assert _source_digest(lf) == _source_digest(crlf) == hashlib.sha256(lf.read_bytes()).hexdigest()


@pytest.mark.parametrize(("parser", "path", "external_id", "digest"), SOURCES)
def test_pinned_native_source_identity(parser, path, external_id, digest):
    assert _source_digest(path) == digest
    source = path.read_text()
    if parser is KingsClub:
        assert source.splitlines()[0] == "#37581342: Limit A-5 Triple Draw - 44/88"
    else:
        root = ET.fromstring(source[source.index("<game ") :].strip())
        assert root.attrib["gametype"] == "63"
        assert root.attrib["realmoney"] == "true"
        assert [
            r.attrib["id"]
            for r in root.findall("round")
            if r.attrib["id"] in {"FIRST_DRAW", "SECOND_DRAW", "THIRD_DRAW"}
        ] == [
            "FIRST_DRAW",
            "SECOND_DRAW",
            "THIRD_DRAW",
        ]
        description = ET.fromstring(source[: source.index("<game ")].strip())
        assert description.attrib == {"type": "A-5 Lowball", "stakes": "Limit $0.50/$1"}
    hand = _hand(parser, path)
    assert int(hand.handid) == external_id
    assert hand.gametype["category"] == "a5_3draw"
    assert hand.gametype["limitType"] == "fl"
    assert hand.gametype["type"] == "ring"


def test_kingsclub_native_decision_facts_and_observed_fold():
    hand = _hand(KingsClub, KINGS)
    contexts = _contexts(hand)
    # Round 1 has one Hero decision and two opponents, not two decisions.
    first = contexts[22]
    assert (first.player_id, first.draw_number, first.cards_drawn) == ("Hero", 1, 1)
    assert dict(first.opponent_cards_drawn) == {"Player2": 2, "Player3": 0}
    assert (first.facing_player, first.facing_action) == ("Player3", "bets")
    # Round 2 includes a tie with Player2 and more cards than Player3.
    second = contexts[29]
    assert (second.player_id, second.draw_number, second.cards_drawn) == ("Hero", 2, 1)
    assert dict(second.opponent_cards_drawn) == {"Player2": 1, "Player3": 0}
    assert (second.facing_player, second.facing_action) == ("Player3", "bets")
    # Round 3: Hero stands pat and bets, Player3 drew one and folds.
    fold = contexts[36]
    assert (fold.player_id, fold.draw_number, fold.cards_drawn) == ("Player3", 3, 1)
    assert dict(fold.opponent_cards_drawn) == {"Hero": 0}
    assert (fold.facing_player, fold.facing_action) == ("Hero", "bets")
    report = analyze_draw_advantage_hands({1: hand})
    rows = [r for r in report.decision_ledger if r["metric"] == "fold_vs_pat" and r["state"] == "eligible"]
    assert [(r["action_no"], r["numerator"]) for r in rows] == [(36, True)]
    first_matrix = [r for r in report.draw_matrix if r["draw_number"] == 1]
    hero_cells = [cell for r in first_matrix for cell in r["pairwise_cells"] if cell["decision_id"][4] == 22]
    assert sorted((c["opponent_id"], c["outcome"]) for c in hero_cells) == [
        ("Player2", "hero_fewer"),
        ("Player3", "hero_more"),
    ]
    assert {r["metric"] for r in report.decision_ledger} == set(DRAW_METRICS)
    assert all(r.numerator <= r.denominator for r in report.rates)
    assert all(r.denominator == 0 for r in report.rates if r.metric == "raise_pat_vs_draw")


def test_merge_explicit_zero_remains_unproven_pat():
    # DRAW text tracks counts, but the export has no explicit stand-pat
    # token or cause. The stored zero must not certify a PAT decision.
    source = MERGE.read_text()
    root = ET.fromstring(source[source.index("<game ") :].strip())
    events = [
        (e.attrib["player"], e.attrib["text"]) for e in root.findall(".//event") if e.attrib.get("type") == "DRAW"
    ]
    assert events == [("3", "1"), ("1", "2"), ("3", "1"), ("1", "1"), ("3", "0"), ("1", "1")]
    hand = _hand(Merge, MERGE)
    contexts = _contexts(hand)
    assert (contexts[10].cards_drawn, dict(contexts[10].opponent_cards_drawn)) == (2, {"Player3": 1})
    assert (contexts[14].cards_drawn, dict(contexts[14].opponent_cards_drawn)) == (1, {"Player3": 1})
    assert (contexts[19].cards_drawn, dict(contexts[19].opponent_cards_drawn)) == (1, {"Player3": None})
    assert contexts[18].cards_drawn is None
    assert contexts[19].can_bet is None


def test_missing_merge_draw_is_not_a_pat(tmp_path):
    source = MERGE.read_text()
    line = next(line for line in source.splitlines(keepends=True) if 'sequence="16" type="DRAW"' in line)
    path = tmp_path / MERGE.name
    path.write_text(source.replace(line, ""))
    contexts = _contexts(_hand(Merge, path))
    hero = next(c for c in contexts.values() if c.player_id == "Hero" and c.draw_number == 3)
    assert dict(hero.opponent_cards_drawn) == {"Player3": None}


@pytest.mark.parametrize(
    "changes",
    [
        {"variant": "a5_1draw"},
        {"opponent_draw_rounds": (("Hero", 2),)},
        {"opponent_cards_drawn": (("Hero", 0), ("Hero", 0))},
        {"opponent_cards_drawn": (("Hero", 6),)},
    ],
)
def test_native_fold_rejects_mismatched_evidence(changes):
    context = _contexts(_hand(KingsClub, KINGS))[36]
    assert not fold_vs_pat(replace(context, **changes), "folds").eligible


def test_native_fold_requires_source_for_actual_bettor():
    context = _contexts(_hand(KingsClub, KINGS))[36]
    sources = tuple(replace(event, player_id="Other") for event in context.draw_observations)
    assert not fold_vs_pat(replace(context, draw_observations=sources), "folds").eligible


@pytest.mark.parametrize("change", ["stale_round", "future_action"])
def test_native_fold_rejects_stale_or_future_source(change):
    context = _contexts(_hand(KingsClub, KINGS))[36]
    sources = tuple(
        replace(event, draw_number=2) if change == "stale_round" else replace(event, source_action_no=37)
        for event in context.draw_observations
    )
    assert not fold_vs_pat(replace(context, draw_observations=sources), "folds").eligible


def test_recorded_raise_does_not_prove_native_raise_rights():
    context = _contexts(_hand(KingsClub, KINGS))[29]
    assert context.can_raise is None
    assert not classify_raise_pat_vs_draw(context, "raises").eligible


def test_observed_fold_does_not_require_hero_draw_count():
    context = _contexts(_hand(KingsClub, KINGS))[36]
    assert fold_vs_pat(replace(context, cards_drawn=None), "folds").eligible


@pytest.mark.parametrize(
    ("parser", "path", "round_counts"),
    [
        (KingsClub, KINGS, [(2, 2, 0, 4, 3, 1), (2, 3, 0, 5, 2, 3), (2, 1, 1, 2, 3, 0)]),
        (Merge, MERGE, [(2, 0, 0, 2, 2, 0), (2, 1, 0, 3, 2, 1), (2, 1, 0, 3, 2, 1)]),
    ],
)
def test_native_seven_metrics_without_invented_room_rights(parser, path, round_counts):
    report = analyze_draw_advantage_hands({1: _hand(parser, path)})
    actual = {(r.draw_number, r.metric): (r.numerator, r.denominator, r.unknown, r.unsupported) for r in report.rates}
    for draw, (unknown, excluded, folds, fold_excluded, check_unknown, check_excluded) in enumerate(round_counts, 1):
        for metric in DRAW_METRICS[:4]:
            assert actual[draw, metric] == (0, 0, unknown, excluded)
        if parser is Merge and draw == 3:
            # Missing PAT evidence leaves the response unknown as well.
            assert actual[draw, "raise_pat_vs_draw"] == (0, 0, 3, 0)
        else:
            assert actual[draw, "raise_pat_vs_draw"] == (0, 0, unknown, excluded)
        assert actual[draw, "fold_vs_pat"] == (folds, folds, 0, fold_excluded)
        if parser is Merge and draw == 3:
            assert actual[draw, "check_raise_draw_disadvantage"] == (0, 0, 3, 0)
        else:
            assert actual[draw, "check_raise_draw_disadvantage"] == (0, 0, check_unknown, check_excluded)


@pytest.mark.parametrize(("parser", "path", "external_id", "_digest"), SOURCES)
def test_native_a5_import_research_and_rebuild(
    importer, fresh_db, legacy_config, tmp_path, parser, path, external_id, _digest
):
    copy = tmp_path / path.name
    shutil.copy(path, copy)
    importer.addImportFile(str(copy), parser.__name__)
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id, siteHandNo FROM Hands")
    ((database_id, site_id),) = cursor.fetchall()
    assert int(site_id) == external_id
    assert database_id != external_id
    cursor.execute(
        "SELECT P.name, HA.actionNo, HA.actionType, HA.numDiscarded "
        "FROM HandsActions HA JOIN Players P ON P.id = HA.playerId "
        f"WHERE HA.handId = {database_id} ORDER BY HA.actionNo"
    )
    rows = cursor.fetchall()
    if parser is KingsClub:
        assert [(name, action, count) for name, _, action, count in rows if action in ("discards", "stands pat")] == [
            ("Player2", "discards", 2),
            ("Player3", "stands pat", 0),
            ("Hero", "discards", 1),
            ("Player2", "discards", 1),
            ("Player3", "stands pat", 0),
            ("Hero", "discards", 1),
            ("Player3", "discards", 1),
            ("Hero", "stands pat", 0),
        ]
    else:
        assert [(name, count) for name, _, action, count in rows if action in ("discards", "stands pat")] == [
            ("Player3", 1),
            ("Hero", 2),
            ("Player3", 1),
            ("Hero", 1),
            ("Player3", 0),
            ("Hero", 1),
        ]

    def report():
        return run_draw_advantage_research(
            fresh_db, {}, load_hand=lambda selected: hand_factory(selected, legacy_config, fresh_db)
        )

    initial = report()
    assert initial.coverage["loaded_hands"] == 1
    assert initial.decision_ledger
    assert all(
        r["database_hand_id"] == database_id and r["site_hand_id"] == external_id for r in initial.decision_ledger
    )
    # Compare each persisted decision to the source oracle, including wager,
    # draw count and eligibility. The database key is independent of the site ID.
    from tools.wave10_statistical_diff import decision_diff

    native = _hand(parser, path)
    native_diff = decision_diff(native.sitename, analyze_draw_advantage_hands({1: native}), native)

    def comparable_diff(result):
        restored = hand_factory(database_id, legacy_config, fresh_db)
        restored.stats.getStats(restored)
        rows = decision_diff(native.sitename, result, restored)
        assert all(row["analysis_key"] == database_id for row in rows)
        return [{key: value for key, value in row.items() if key != "analysis_key"} for row in rows]

    assert comparable_diff(initial) == [
        {key: value for key, value in row.items() if key != "analysis_key"} for row in native_diff
    ]
    for rate in initial.rates:
        details = initial.decision_ledger if rate.metric in DRAW_METRICS else initial.transition_details
        ledger = [
            r
            for r in details
            if (r["variant"], r["rule_version"], r["draw_number"], r["metric"])
            == (rate.variant, rate.rule_version, rate.draw_number, rate.metric)
        ]
        assert sum(r["state"] == "eligible" for r in ledger) == rate.denominator
        assert sum(r["numerator"] is True for r in ledger) == rate.numerator
    importer.addImportFile(str(copy), parser.__name__)
    importer.runImport()
    fresh_db.rebuild_cache(None, None, "HudCache")
    rebuilt = report()
    assert comparable_diff(rebuilt) == comparable_diff(initial)
    assert rebuilt.rates == initial.rates
    assert rebuilt.decision_ledger == initial.decision_ledger
    assert rebuilt.transition_details == initial.transition_details
    assert rebuilt.draw_matrix == initial.draw_matrix


def test_published_decision_diff_matches_native_reports():
    import csv

    from tools.wave10_statistical_diff import decision_diff

    with (ROOT / "docs/wave10-a5-decision-diff.csv").open(newline="", encoding="utf-8") as source:
        published = list(csv.DictReader(source))
    actual = []
    for parser, path, *_ in SOURCES:
        hand = _hand(parser, path)
        report = analyze_draw_advantage_hands({1: hand})
        actual.extend(decision_diff(hand.sitename, report, hand))
    assert len(actual) == len(published) == 140
    assert [{key: str(value) for key, value in row.items()} for row in actual] == published


def test_decision_diff_rejects_changed_source_bytes(tmp_path):
    from tools.wave10_statistical_diff import verify_source

    changed = tmp_path / KINGS.name
    changed.write_bytes(KINGS.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="source identity mismatch"):
        verify_source("KingsClub", changed)


@pytest.mark.parametrize(("parser", "path", "external_id", "_digest"), SOURCES)
def test_native_normalized_identifier_matches_independent_annotation(parser, path, external_id, _digest):
    from tools.wave10_statistical_diff import NORMALIZED_IDS

    hand = _hand(parser, path)
    assert int(hand.handid) == NORMALIZED_IDS[hand.sitename] == external_id


def test_decision_diff_rejects_changed_wager():
    from tools.wave10_statistical_diff import decision_diff

    hand = _hand(KingsClub, KINGS)
    report = analyze_draw_advantage_hands({1: hand})
    hand.stats.getHandsActions()[21]["amount"] += 1
    with pytest.raises(ValueError, match="wager or draw mismatch"):
        decision_diff("KingsClub", report, hand)


@pytest.mark.parametrize(("parser", "path", "external_id", "_digest"), SOURCES)
def test_native_a5_persisted_wager_mutation_is_detected_and_restored(
    importer, fresh_db, legacy_config, tmp_path, parser, path, external_id, _digest
):
    from tools.wave10_statistical_diff import SOURCE_WAGERS, decision_diff

    copy = tmp_path / path.name
    shutil.copyfile(path, copy)
    importer.addImportFile(str(copy), parser.__name__)
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    try:
        cursor.execute("SELECT id FROM Hands")
        ((hand_id,),) = cursor.fetchall()
        original = hand_factory(hand_id, legacy_config, fresh_db)
        original.stats.getStats(original)
        report = run_draw_advantage_research(fresh_db, {}, load_hand=lambda selected: hand_factory(selected, legacy_config, fresh_db))
        site = original.sitename
        baseline = decision_diff(site, report, original)
        action_no = next(index for index, (_, wager, _) in SOURCE_WAGERS[site].items() if wager > 0)
        # This database is the disposable fixture. Change one persisted cent,
        # commit it, and reload through the normal hand reconstruction path.
        cursor.execute("UPDATE HandsActions SET amount=amount+1 WHERE handId=? AND actionNo=?", (hand_id, action_no))
        assert cursor.rowcount == 1
        fresh_db.connection.commit()
        try:
            changed = hand_factory(hand_id, legacy_config, fresh_db)
            changed.stats.getStats(changed)
            with pytest.raises(ValueError, match="wager or draw mismatch"):
                decision_diff(site, report, changed)
        finally:
            cursor.execute("UPDATE HandsActions SET amount=amount-1 WHERE handId=? AND actionNo=?", (hand_id, action_no))
            fresh_db.connection.commit()
        restored = hand_factory(hand_id, legacy_config, fresh_db)
        restored.stats.getStats(restored)
        assert decision_diff(site, report, restored) == baseline
        assert int(restored.handid) == external_id
        cursor.execute("SELECT siteHandNo FROM Hands WHERE id=?", (hand_id,))
        assert int(cursor.fetchone()[0]) == external_id
    finally:
        cursor.close()
