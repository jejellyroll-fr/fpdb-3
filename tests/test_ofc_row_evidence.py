from itertools import permutations

from fpdb_3_legacy.ofc_row_evidence import attribute_ofc_rows


def test_native_ten_spelling_cannot_hide_a_duplicate():
    result = attribute_ofc_rows(
        [
            {"cards": ["10c", "As", "Ah"], "row": "top", "player": "a", "source": "test"},
            {"cards": ["Tc", "2c", "3c", "4c", "5c"], "row": "middle", "player": "b", "source": "test"},
        ]
    )
    assert not result["assigned"]
    assert result["errors"]


def test_native_rows_do_not_gain_owners_from_order_or_strength():
    rows = [
        {"cards": ["Qs", "Qc", "Jd"], "row": "top"},
        {"cards": ["Qh", "6s", "6c", "5h", "5d"], "row": None},
    ]
    for order in permutations(rows):
        result = attribute_ofc_rows(list(order))
        assert not result["assigned"]
        assert len(result["unassigned"]) == 2
        assert {r["row"] for r in result["unassigned"]} == {"top", None}


def test_explicit_evidence_keeps_a_foul_in_its_original_rows():
    rows = [
        {"cards": ["As", "Ah", "Ad"], "row": "top", "player": "alice", "source": "snapshot"},
        {"cards": ["2c", "3c", "4c", "5c", "7d"], "row": "middle", "player": "alice", "source": "snapshot"},
        {"cards": ["2d", "3d", "4d", "5d", "7c"], "row": "bottom", "player": "alice", "source": "snapshot"},
    ]
    result = attribute_ofc_rows(rows)
    assert result["assigned"]["alice"]["top"] == ["As", "Ah", "Ad"]
    assert result["assigned"]["alice"]["middle"] == rows[1]["cards"]
    assert not result["errors"]


def test_duplicate_invalid_and_unproven_owner_are_not_assigned():
    rows = [
        {"cards": ["As", "Ah", "Ad"], "row": "top", "player": "alice", "source": "snapshot"},
        {"cards": ["As", "2c", "3c", "4c", "5c"], "row": "middle", "player": "alice", "source": "snapshot"},
        {"cards": ["Xx", "2d", "3d"], "row": "top"},
        {"cards": ["Ks", "Kh", "Kd"], "row": "top", "player": "bob"},
    ]
    result = attribute_ofc_rows(rows)
    assert not result["assigned"]
    assert result["errors"]
    assert len(result["unassigned"]) == 4
