"""Decision rights across independently parsed synthetic mixed-game rotations."""

from dataclasses import replace
from decimal import Decimal

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.fixed_limit_eligibility import FixedLimitRules, fixed_limit_timeline
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.player_situations import decision_contexts
from tests.test_mixed_intake_synthetic import _parse, _rotation


def _rules(hand):
    # These are explicit synthetic policies, not claims about room rules.
    # Distinct provenance makes accidental reuse between games observable.
    variant = hand.gametype["category"]
    rules = {
        street: FixedLimitRules(
            Decimal("100" if street < 2 else "200"),
            4,
            rule_provenance=f"synthetic-{variant}",
            stud_bring_in=Decimal("20") if variant in {"razz", "studhi", "studhilo"} else None,
        )
        for street in range(len(hand.actionStreets) - 1)
    }
    return rules


def _decisions(hand):
    hand.stats.getStats(hand)
    rules = _rules(hand)
    stacks = {name: Decimal(str(stack)) for _seat, name, stack, *_ in hand.players}
    timeline = fixed_limit_timeline(
        hand.actions, hand.actionStreets, stacks,
        {street: rule.bet_size for street, rule in rules.items()}, 4, rules_by_street=rules,
    )
    contexts = decision_contexts(hand, hand.stats.getHandsPlayers(), hand.stats.getHandsActions(), timeline)
    return timeline, contexts


def test_mixed_switches_match_standalone_decisions_and_strict_prefixes(tmp_path, legacy_config):
    histories = _rotation()
    histories.append(histories[0].replace("Hand #990001", "Hand #990099"))
    combined = tmp_path / "rotation.txt"
    combined.write_text("\n".join(histories), encoding="utf-8")
    hands = _parse(combined, legacy_config)
    assert len(hands) == len(histories)
    variants = ["razz", "studhi", "studhilo", "omahahi", "27_3draw", "holdem", "razz"]
    first_players = ["bob", "frank", "carol", "dave", "carol", "dave", "bob"]
    for index, (history, hand, variant) in enumerate(zip(histories, hands, variants, strict=True)):
        path = tmp_path / f"single-{index}.txt"
        path.write_text(history, encoding="utf-8")
        (single,) = _parse(path, legacy_config)
        timeline, contexts = _decisions(hand)
        separate_timeline, separate_contexts = _decisions(single)
        assert timeline and contexts
        assert timeline == separate_timeline
        assert contexts == separate_contexts
        assert {c.variant for c in contexts} == {variant}
        assert contexts[0].player_id == first_players[index]
        assert all(c.rule_provenance == f"synthetic-{variant}" for c in contexts)
        assert all(c.fixed_limit_facts is not None for c in contexts)

        # Truncate the action stream at each decision, retaining the action
        # itself. Later bets, folds and exchanges cannot change that decision.
        action_no = 0
        checked = set()
        rules = _rules(hand)
        sizes = {i: rule.bet_size for i, rule in rules.items()}
        stacks = {name: Decimal(str(stack)) for _seat, name, stack, *_ in hand.players}
        for street_index, street in enumerate(hand.actionStreets):
            for position, _action in enumerate(hand.actions.get(street, ())):
                action_no += 1
                key = (street_index - 1, action_no)
                if key not in timeline:
                    continue
                checked.add(key)
                prefix = {
                    name: list(hand.actions.get(name, ())) if i < street_index else
                    list(hand.actions.get(name, ()))[:position + 1] if i == street_index else []
                    for i, name in enumerate(hand.actionStreets)
                }
                truncated = fixed_limit_timeline(prefix, hand.actionStreets, stacks, sizes, 4, rules_by_street=rules)
                assert truncated[key] == timeline[key]
        assert checked and checked == set(timeline)


def test_persisted_rotation_preserves_decision_facts_after_duplicate_and_rebuild(
    importer, fresh_db, legacy_config, tmp_path
):
    histories = _rotation()
    histories.append(histories[0].replace("Hand #990001", "Hand #990099"))
    source = tmp_path / "rotation.txt"
    source.write_text("\n".join(histories), encoding="utf-8")
    parsed = _parse(source, legacy_config)
    assert len(parsed) == len(histories)
    expected = {}
    for hand in parsed:
        timeline, contexts = _decisions(hand)
        expected[str(hand.handid)] = (timeline, tuple(replace(c, hand_id=0) for c in contexts))
    assert len(expected) == len(histories)

    importer.addImportFile(str(source), "PokerStars")
    assert importer.runImport()[0] == len(histories)
    duplicate = tmp_path / "duplicate.txt"
    duplicate.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
    importer.addImportFile(str(duplicate), "PokerStars")
    assert importer.runImport()[:2] == (0, len(histories))

    def check(db):
        cursor = db.get_cursor()
        try:
            cursor.execute("SELECT id, siteHandNo FROM Hands")
            ids = {str(site_id): local_id for local_id, site_id in cursor.fetchall()}
        finally:
            cursor.close()
        assert ids.keys() == expected.keys()
        for site_id, local_id in ids.items():
            hand = hand_factory(local_id, legacy_config, db)
            timeline, contexts = _decisions(hand)
            assert (timeline, tuple(replace(c, hand_id=0) for c in contexts)) == expected[site_id]

    check(fresh_db)
    fresh_db.rebuild_cache(None, None, "HudCache")
    reopened = Database(legacy_config)
    try:
        check(reopened)
    finally:
        reopened.close_connection()
