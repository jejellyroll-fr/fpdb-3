"""Contributor inventory must apply the same encoding policy as transformation."""

import pytest

from fpdb_3_legacy.hh_batch import inventory
from fpdb_3_legacy.hh_batch.contracts import BatchOptions, InputStatus, Profile
from fpdb_3_legacy.hh_batch.engine import build_preview
from tests.helpers.hh_synthetic import HORSE_TRANSCRIPT


@pytest.mark.parametrize("encoding", ["cp1252", "utf-16"])
def test_contributor_rejects_legacy_encodings_at_inventory(tmp_path, encoding):
    source = tmp_path / "private-name.txt"
    raw = HORSE_TRANSCRIPT.replace("Alice", "Élise").encode(encoding)
    source.write_bytes(raw)
    (legacy,) = inventory.collect_inputs([source])
    assert legacy.status is InputStatus.SUPPORTED
    (item,) = inventory.collect_inputs([source], contributor=True)
    assert (item.status, item.reason) == (InputStatus.UNSUPPORTED, "privacy.unsupported_encoding")
    preview = build_preview([source], BatchOptions(profile=Profile.CONTRIBUTOR), tmp_path / "stage")
    assert not preview.report.ready
    assert any(f.code == "privacy.unsupported_encoding" for file in preview.report.files for f in file.findings)
    assert source.read_bytes() == raw
    assert not list((preview.staging_dir / "out").glob("*"))


@pytest.mark.parametrize("prefix", [b"", bytes.fromhex("efbbbf")])
def test_contributor_inventory_accepts_utf8_with_bom_and_crlf(tmp_path, prefix):
    source = tmp_path / "history.txt"
    source.write_bytes(prefix + HORSE_TRANSCRIPT.replace("\n", "\r\n").encode("utf-8"))
    (item,) = inventory.collect_inputs([source], contributor=True)
    assert (item.status, item.room) == (InputStatus.SUPPORTED, "PokerStars")
