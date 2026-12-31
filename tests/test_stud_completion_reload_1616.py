"""Stud completion rights survive native parsing, SQL reload and reimport."""

from decimal import Decimal as D
from pathlib import Path

import pytest

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.fixed_limit_eligibility import FixedLimitRules, fixed_limit_timeline
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.player_situations import decision_contexts
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars

FIXTURES = Path(__file__).parent / "fixtures" / "hands" / "pokerstars" / "stud"


def _timeline(hand, small, bring_in):
    sizes = {i: small if i < 2 else small * 2 for i in range(len(hand.actionStreets) - 1)}
    rules = {
        i: FixedLimitRules(size, 4, stud_bring_in=bring_in if i == 0 else None,
                           rule_provenance="synthetic test policy")
        for i, size in sizes.items()
    }
    stacks = {name: D(stack) for _seat, name, stack, *_ in hand.players}
    return fixed_limit_timeline(hand.actions, hand.actionStreets, stacks, sizes, 4, rules_by_street=rules)


@pytest.mark.parametrize(("fixture", "small", "bring_in", "expected"), [
    ("7stud.txt", D("1"), D(".25"), [True, True]),
    ("razz.txt", D(".04"), D(".02"), [True, False]),
])
def test_native_completion_rights_survive_reload(importer, fresh_db, fixture, small, bring_in, expected):
    path = FIXTURES / fixture
    config = Config(file="HUD_config.xml.example")
    parsed = PokerStars(config=config, in_path="synthetic", autostart=False).processHand(
        path.read_text(encoding="utf-8")
    )
    baseline = _timeline(parsed, small, bring_in)
    assert [d.can_complete for (street, _), d in baseline.items() if street == 0] == expected

    declaration = SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)
    for iteration in range(2):
        importer.clearFileList()
        assert importer.addImportFile(str(path), "PokerStars", source_declaration=declaration)
        stored, duplicates, *_ = importer.runImport()
        assert (stored, duplicates) == ((1, 0) if iteration == 0 else (0, 1))
        cursor = fresh_db.get_cursor()
        cursor.execute("SELECT id FROM Hands")
        (hand_id,) = cursor.fetchone()
        assert cursor.fetchone() is None
        loaded = hand_factory(hand_id, fresh_db.config, fresh_db)
        loaded.stats.getStats(loaded)
        reloaded = _timeline(loaded, small, bring_in)
        assert reloaded == baseline
        contexts = decision_contexts(loaded, legal_decisions=reloaded)
        assert [c.can_complete for c in contexts if c.street == 0] == expected
