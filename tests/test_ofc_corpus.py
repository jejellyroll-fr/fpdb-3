import json
from pathlib import Path

import pytest

from fpdb_3_legacy.ofc_cards import CARD_DOMAIN
from fpdb_3_legacy.ofc_corpus import redact_native_summaries

FIXTURES = Path(__file__).parent / "fixtures" / "ofc"


def test_native_corpus_matches_reviewed_manifest():
    manifest = json.loads((FIXTURES / "manifest.json").read_text())["samples"][1]
    samples = json.loads((FIXTURES / manifest["file"]).read_text())
    assert len(samples) == manifest["hands"]
    for field, expected in (
        ("result", "scored_hands"),
        ("showdown_rows", "rows_present"),
        ("game_start", "starts"),
        ("game_complete", "ends"),
    ):
        assert sum(bool(s[field]) for s in samples) == manifest[expected]
    scored = {s["result"]["hand_number"]: s["result"]["scores"] for s in samples if s["result"] and s["table_id"] == 1}
    assert scored == {
        1: {"Player 3": "4", "Player 4": "-4"},
        2: {"Player 3": "2", "Player 4": "-2"},
        3: {"Player 3": "-15", "Player 4": "15"},
    }
    for sample in samples:
        assert not any(row.get("player") for row in sample["showdown_rows"])
        assert all(card in CARD_DOMAIN for row in sample["showdown_rows"] for card in row["cards"])
    assert redact_native_summaries(samples) == samples


def test_redaction_drops_private_fields_and_is_repeatable():
    source = [
        {
            "hand_id": "private hand",
            "table_id": "private table",
            "table_name": "secret table",
            "timestamp": "private timestamp",
            "raw_refs": ["/private/path"],
            "variant": "pineapple",
            "result": {"scores": {"Private Name": -5}, "text": "secret chat"},
            "total": {"scores": {"Private Name": 0}},
            "showdown_rows": [{"cards": ["10c", "As", "Ah"], "row": "top", "player": "Private Name"}],
            "fantasy_land": [{"player": "Private Name", "button_moved": False}],
            "payouts": [{"player": "Private Name", "amount_displayed": "2.50"}],
        }
    ]
    result = redact_native_summaries(source)
    assert result == redact_native_summaries(source)
    encoded = json.dumps(result)
    assert all(value not in encoded for value in ("private", "Private Name", "secret", "/path"))
    assert result[0]["showdown_rows"][0]["cards"] == ["Tc", "As", "Ah"]
    assert result[0]["result"]["scores"] == {"Player 1": "-5"}
    assert result[0]["total"]["scores"] == {"Player 1": "0"}
    assert result[0]["fantasy_land"][0]["player"] == "Player 1"


def test_privacy_rejects_non_numeric_fields():
    with pytest.raises(ValueError):
        redact_native_summaries([{"hand_id": 1, "game_start": {"planned_hands": "secret"}}])
