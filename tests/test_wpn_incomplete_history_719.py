"""An unfinished synthetic WPN hand must not reach HUD stats or auto-notes."""

from fpdb_3_legacy import AutoNotes, hud_room_policy
from fpdb_3_legacy.Importer import Importer


def history(number, *, completed):
    opening = f"""Hand #{number} - Holdem(No Limit) - $0.05/$0.10 - 2026/01/01 12:00:00 UTC
Synthetic 6-max Seat #1 is the button
Seat 1: Aster ($10.00)
Seat 2: Beryl ($10.00)
Aster posts the small blind $0.05
Beryl posts the big blind $0.10
*** HOLE CARDS ***
Dealt to Aster [As Kc]
"""
    if not completed:
        return opening
    return opening + """Aster folds
Uncalled bet ($0.05) returned to Beryl
Beryl collected $0.10 from pot
*** SUMMARY ***
Total pot $0.10 | Rake $0.00
Seat 1: Aster folded before Flop
Seat 2: Beryl did not show and won $0.10
"""


def test_unfinished_wpn_hand_never_updates_live_caches_or_notes(tmp_path, fresh_db, legacy_config, monkeypatch):
    monkeypatch.setattr(hud_room_policy, "user_names", lambda *_: {"Aster"})
    rule = AutoNotes.AutoNoteRule("probe_719", 1, "Probe", "{player} sat here", lambda *_: True, lambda *_: {})
    rules = AutoNotes.AutoNoteRuleSet("probe_719", (rule,), lambda _hand: True)
    monkeypatch.setattr(AutoNotes, "_rule_sets_for_hand", lambda *_a, **_kw: (rules,))
    importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
    importer.database.disconnect()
    importer.database = fresh_db
    importer.setCallHud(False)
    path = tmp_path / "WinningPoker.txt"
    path.write_text(history(1001, completed=True) + "\n" + history(1002, completed=False), encoding="utf-8")
    assert importer.addImportFile(str(path), site="WinningPoker")
    result = importer.runImport()
    assert result[0] == 1
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT siteHandNo FROM Hands ORDER BY siteHandNo")
    assert cursor.fetchall() == [(1001,)]
    cursor.execute("SELECT SUM(n) FROM HudCache")
    assert cursor.fetchone()[0] == 2
    cursor.execute("SELECT COUNT(*) FROM PlayerAutoNotes")
    notes_before = cursor.fetchone()[0]
    assert notes_before > 0

    # A later export of the same hand becomes eligible only after its result.
    finished = tmp_path / "WinningPoker-finished.txt"
    finished.write_text(history(1002, completed=True).replace("Synthetic 6-max", "NextTable 6-max"), encoding="utf-8")
    assert importer.addImportFile(str(finished), site="WinningPoker")
    assert importer.runImport()[0] == 1
    cursor.execute("SELECT siteHandNo FROM Hands ORDER BY siteHandNo")
    assert cursor.fetchall() == [(1001,), (1002,)]
    cursor.execute("SELECT SUM(n) FROM HudCache")
    assert cursor.fetchone()[0] == 4
    cursor.execute("SELECT COUNT(*) FROM PlayerAutoNotes")
    notes_after = cursor.fetchone()[0]
    assert notes_after == 2 * notes_before
    fresh_db.rebuild_cache()
    cursor.execute("SELECT SUM(n) FROM HudCache")
    assert cursor.fetchone()[0] == 4
    cursor.execute("SELECT COUNT(*) FROM PlayerAutoNotes")
    assert cursor.fetchone()[0] == notes_after
