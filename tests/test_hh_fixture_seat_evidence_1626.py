"""The developer fixture profile must use the scoped parser's seat observations."""

import pytest

from fpdb_3_legacy.hh_batch.contracts import BatchOptions, Profile
from fpdb_3_legacy.hh_batch.engine import build_preview
from tests.helpers.hh_synthetic import HAND_IDS, HOLDEM_HAND, HORSE_TRANSCRIPT, PLAYERS, STUD_HI_HAND
from tests.test_anonymize_hh import CASH, _sitting_out_names


@pytest.mark.parametrize("history", [HOLDEM_HAND, STUD_HI_HAND, HORSE_TRANSCRIPT])
def test_real_fixture_profile_validates_scoped_seats(tmp_path, history):
    source = tmp_path / "synthetic.txt"
    source.write_text(history, encoding="utf-8")
    original = source.read_bytes()
    result = build_preview(
        [source],
        BatchOptions(profile=Profile.DEVELOPER_FIXTURE, room="PokerStars"),
        tmp_path / "stage",
    )
    assert result.report.ready, [(f.code, f.hand_ordinal) for f in result.report.findings]
    assert result.report.files[0].hands > 0
    assert set(PLAYERS) <= set(result.mapping["names"])
    output = (result.staging_dir / "out" / result.report.files[0].output_name).read_text(encoding="utf-8")
    assert not any(name in output for name in PLAYERS)
    assert any(hand_id in output for hand_id in HAND_IDS)  # Fixture mode retains IDs.
    assert source.read_bytes() == original


def test_fixture_profile_masks_inactive_source_seats(tmp_path):
    source = tmp_path / "cash.txt"
    text = CASH.read_text(encoding="utf-8")
    source.write_text(text, encoding="utf-8")
    inactive = _sitting_out_names(text)
    assert inactive
    result = build_preview(
        [source],
        BatchOptions(profile=Profile.DEVELOPER_FIXTURE, room="Unibet"),
        tmp_path / "stage",
    )
    assert result.report.ready, [(f.code, f.hand_ordinal) for f in result.report.findings]
    assert inactive <= set(result.mapping["names"])
    output = (result.staging_dir / "out" / result.report.files[0].output_name).read_text(encoding="utf-8")
    assert not any(name in output for name in inactive)
    assert source.read_text(encoding="utf-8") == text


def test_fixture_profile_rejects_unknown_hero(tmp_path):
    source = tmp_path / "synthetic.txt"
    source.write_text(HOLDEM_HAND, encoding="utf-8")
    result = build_preview(
        [source],
        BatchOptions(profile=Profile.DEVELOPER_FIXTURE, room="PokerStars", hero="Missing"),
        tmp_path / "stage",
    )
    assert not result.report.ready
    assert any(f.code == "identity.unknown_hero" for f in result.report.findings), [f.code for f in result.report.findings]


def test_fixture_hero_must_appear_in_current_inputs(tmp_path):
    import json

    source = tmp_path / "synthetic.txt"
    source.write_text(HOLDEM_HAND, encoding="utf-8")
    mapping = tmp_path / "mapping.json"
    mapping.write_text(json.dumps({
        "names": {"PriorPlayer": "anonnine"},
    }), encoding="utf-8")
    result = build_preview(
        [source],
        BatchOptions(profile=Profile.DEVELOPER_FIXTURE, room="PokerStars",
                     hero="PriorPlayer", mapping_path=mapping),
        tmp_path / "stage",
    )
    assert not result.report.ready
    assert any(f.code == "identity.unknown_hero" for f in result.report.findings), [f.code for f in result.report.findings]
