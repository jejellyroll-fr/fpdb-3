"""PHH draw exports preserve observed counts without inventing card identities."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.phh_export import (
    _draw_actions,
    _draw_evidence_restriction,
    export_hand_to_phh,
    phh_export_capability,
)
from fpdb_3_legacy.phh_import import PHHDocument, PHHImportError, build_hand, iter_documents


def test_count_only_discard_does_not_become_a_pat_or_infer_kept_cards():
    hand = SimpleNamespace(
        actions={"DRAWONE": [("A", "discards", 2), ("B", "stands pat")]},
        holecards={"DRAWONE": {"A": ([], ["Ac", "Kd", "0x", "0x", "0x"])}},
    )
    previous = {"A": ["0x"] * 5, "B": ["2c", "3d", "4h", "5s", "7c"]}
    result = []
    _draw_actions(hand, "DRAWONE", ["A", "B"], {"A": "p1", "B": "p2"}, previous, result)
    assert result == ["p1 sd ????", "p2 sd", "d dh p1 ????"]
    assert previous["B"] == ["2c", "3d", "4h", "5s", "7c"]


def test_explicit_replacements_are_preserved_and_missing_slots_padded():
    hand = SimpleNamespace(
        actions={"DRAWONE": [("A", "discards", 2)]},
        holecards={"DRAWONE": {"A": (["Ac"], ["2c", "3d", "4h"])}},
    )
    result = []
    _draw_actions(hand, "DRAWONE", ["A"], {"A": "p1"}, {"A": ["0x"] * 5}, result)
    assert result == ["p1 sd ????", "d dh p1 Ac??"]


@pytest.mark.parametrize("previous", [["0x"] * 5, ["2c", "3d", "4h", "5s", "7c"]])
def test_full_discard_preserves_known_final_holding(previous):
    final = ["2c", "3d", "4h", "5s", "7c"]
    hand = SimpleNamespace(
        actions={"DRAWONE": [("A", "discards", 5)]},
        holecards={"DRAWONE": {"A": ([], final)}},
    )
    result = []
    _draw_actions(hand, "DRAWONE", ["A"], {"A": "p1"}, {"A": previous}, result)
    assert result == ["p1 sd ??????????", "d dh p1 2c3d4h5s7c"]


def test_partial_holding_does_not_prove_all_four_replacements():
    hand = SimpleNamespace(
        actions={"DRAWONE": [("A", "discards", 4)]},
        holecards={"DRAWONE": {"A": ([], ["2c", "3d", "4h", "5s"])}},
    )
    result = []
    _draw_actions(hand, "DRAWONE", ["A"], {"A": "p1"}, {"A": ["0x"] * 5}, result)
    assert result == ["p1 sd ????????", "d dh p1 ????????"]


@pytest.mark.parametrize("count", [None, True, 0, 6, 1.5, "2"])
def test_unrepresentable_discard_counts_are_refused(count):
    hand = SimpleNamespace(actions={"DRAWONE": [("A", "discards", count)]}, holecards={})
    with pytest.raises(PHHImportError, match="valid card count"):
        _draw_actions(hand, "DRAWONE", ["A"], {"A": "p1"}, {}, [])


def test_count_only_exchange_reimports_as_a_draw(tmp_path):
    source = Path(__file__).parent / "fixtures/phh/single_draw.phh"
    text = source.read_text(encoding="utf-8").replace("d dh p3 9s8h6c3d2h", "d dh p3 ??????????")
    text = text.replace("p3 sd 9s", "p3 sd ??").replace("d dh p3 Kh", "d dh p3 ??")
    path = tmp_path / "source.phh"
    path.write_text(text, encoding="utf-8")
    hand = build_hand(next(item for item in iter_documents(path) if isinstance(item, PHHDocument)))
    del hand._phh_source_data
    exported = export_hand_to_phh(hand)
    assert '"p3 sd ??"' in exported and '"d dh p3 ??"' in exported
    path.write_text(exported, encoding="utf-8")
    rebuilt = build_hand(next(item for item in iter_documents(path) if isinstance(item, PHHDocument)))
    assert any(action[0:2] == ("p3", "discards") and action[2] == 1 for action in rebuilt.actions["DRAWONE"])


def partial_draw_document():
    source = Path(__file__).parent / "fixtures/phh/single_draw.phh"
    return (
        source.read_text(encoding="utf-8")
        .replace("d dh p3 9s8h6c3d2h", "d dh p3 9s8h??????")
        .replace("p3 sd 9s", "p3 sd 9s??")
        .replace("d dh p3 Kh", "d dh p3 Kh??")
    )


def test_partially_known_replacements_survive_export_and_reimport(tmp_path):
    path = tmp_path / "source.phh"
    path.write_text(partial_draw_document(), encoding="utf-8")

    def read_hand():
        return build_hand(next(item for item in iter_documents(path) if isinstance(item, PHHDocument)))

    hand = read_hand()
    del hand._phh_source_data
    exported = export_hand_to_phh(hand)
    assert '"p3 sd 9s??"' in exported
    assert '"d dh p3 Kh??"' in exported
    path.write_text(exported, encoding="utf-8")
    rebuilt = read_hand()
    assert any(action[:3] == ("p3", "discards", 2) for action in rebuilt.actions["DRAWONE"])
    assert rebuilt.holecards["DRAWONE"]["p3"][0] == ["Kh", "0x"]
    assert len(rebuilt.holecards["DRAWONE"]["p3"][1]) == 3


def test_sql_reload_preserves_explicit_replacements_and_refuses_legacy_ambiguity(tmp_path, importer, fresh_db, legacy_config):
    from fpdb_3_legacy.Hand import hand_factory

    path = tmp_path / "source.phh"
    path.write_text(partial_draw_document(), encoding="utf-8")
    assert importer.addImportFile(str(path))
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands")
    (hand_id,) = cursor.fetchone()
    hand = hand_factory(hand_id, legacy_config, fresh_db)
    assert hand.drawReplacementEvidence["DRAWONE", "p3"] == ("Kh", "0x")
    assert phh_export_capability(hand).supported
    exported = export_hand_to_phh(hand)
    assert '"d dh p3 Kh??"' in exported
    path.write_text(exported, encoding="utf-8")
    rebuilt = build_hand(next(item for item in iter_documents(path) if isinstance(item, PHHDocument)))
    assert rebuilt.drawReplacementEvidence["DRAWONE", "p3"] == ("Kh", "0x")
    cursor.execute("UPDATE Hands SET drawReplacementEvidence=NULL WHERE id=?", (hand_id,))
    fresh_db.commit()
    hand = hand_factory(hand_id, legacy_config, fresh_db)
    capability = phh_export_capability(hand)
    assert not capability.supported
    assert "cannot be distinguished" in capability.reason
    with pytest.raises(PHHImportError, match="cannot be distinguished"):
        export_hand_to_phh(hand)


@pytest.mark.parametrize("cards", ["9", "9s8h7d"])
def test_inconsistent_discard_cards_are_refused(cards):
    hand = SimpleNamespace(actions={"DRAWONE": [("A", "discards", 2, cards)]}, holecards={})
    with pytest.raises(PHHImportError, match="recorded count"):
        _draw_actions(hand, "DRAWONE", ["A"], {"A": "p1"}, {}, [])


@pytest.mark.parametrize("size", [4, 5])
def test_full_discard_proves_replacements_even_with_unknown_opening(size):
    final = ["2c", "3d", "4h", "5s", "7c"][:size]
    hand = SimpleNamespace(
        actions={"DRAWONE": [("A", "discards", size)]},
        holecards={"DEAL": {"A": ([], ["0x"] * size)}, "DRAWONE": {"A": ([], final)}},
    )
    assert _draw_evidence_restriction(hand) is None
    result = []
    _draw_actions(hand, "DRAWONE", ["A"], {"A": "p1"}, {"A": ["0x"] * size}, result)
    assert result == [f"p1 sd {'??' * size}", f"d dh p1 {''.join(final)}"]
