"""Private handoff packages contain only the selected, revalidated copies."""

import json
import zipfile

import pytest

from fpdb_3_legacy.hh_batch.contracts import BatchError, BatchOptions, Selection
from fpdb_3_legacy.hh_batch.engine import build_preview
from fpdb_3_legacy.hh_batch.package import build_package
from tests.helpers.hh_synthetic import HAND_IDS, HORSE_TRANSCRIPT, PLAYERS, archived


@pytest.fixture
def reviewed(tmp_path):
    source = tmp_path / "private-path" / "hidden-name.txt"
    source.parent.mkdir()
    text = archived(HORSE_TRANSCRIPT).replace("*** SUMMARY ***", 'Alice said, "PRIVATE_CHAT"\n*** SUMMARY ***', 1)
    source.write_text(text, encoding="utf-8")
    preview = build_preview([source], BatchOptions(), tmp_path / "stage")
    assert preview.report.ready
    return source, preview


def test_partial_rotation_and_offer_contain_only_approved_data(reviewed, tmp_path):
    source, preview = reviewed
    target = tmp_path / "private.zip"
    result = build_package(
        preview,
        [Selection(1, (1, 2), "M02")],
        target,
        descriptors={"room": "PokerStars", "format": "tournament", "year": "2024"},
    )
    assert result.offer_text == "M02 · tournament · PokerStars · 2024"
    assert source.exists()
    with zipfile.ZipFile(target) as archive:
        assert archive.namelist() == ["history-0001.txt", "privacy-report.json"]
        contents = [archive.read(name).decode() for name in archive.namelist()]
    history, manifest = contents
    assert history.count("PokerStars Hand #") == 2
    assert "Omaha Hi/Lo" not in history
    assert not any(name in history + manifest + result.offer_text for name in PLAYERS)
    assert not any(value in history + manifest + result.offer_text for value in HAND_IDS)
    assert all(
        value not in "".join(contents) + result.offer_text for value in ("PRIVATE_CHAT", "hidden-name", str(tmp_path))
    )
    report = json.loads(manifest)
    assert report["selected_hands"] == 2 and report["files"][0]["case"] == "M02"
    assert report["handoff"] == "private-review"


@pytest.mark.parametrize(
    "selection,code",
    [
        (Selection(1, (1, 3), "M02"), "package.window_not_consecutive"),
        (Selection(1, (1,), "M02"), "package.window_not_consecutive"),
        (Selection(1, (1, 1)), "package.unknown_hand"),
        (Selection(1, (99,)), "package.unknown_hand"),
        (Selection(2), "package.unknown_file"),
        (Selection(1, (), "S01"), "package.empty_selection"),
    ],
)
def test_invalid_selections_leave_no_archive(reviewed, tmp_path, selection, code):
    _, preview = reviewed
    target = tmp_path / "never.zip"
    with pytest.raises(BatchError, match=code):
        build_package(preview, [selection], target)
    assert not target.exists()


def test_source_and_staged_changes_are_rejected(reviewed, tmp_path):
    source, preview = reviewed
    source.write_text("changed", encoding="utf-8")
    target = tmp_path / "never.zip"
    with pytest.raises(BatchError, match="save.source_changed"):
        build_package(preview, [Selection(1)], target)
    assert not target.exists()


def test_changed_staged_copy_and_private_descriptors_are_rejected(reviewed, tmp_path):
    _, preview = reviewed
    target = tmp_path / "never.zip"
    with pytest.raises(BatchError, match="package.descriptor_rejected"):
        build_package(preview, [Selection(1, (1,), "S01")], target, descriptors={"room": "PRIVATE_NAME"})
    staged = preview.staging_dir / "out" / preview.report.files[0].output_name
    staged.write_text("changed", encoding="utf-8")
    with pytest.raises(BatchError, match="save.staging_changed"):
        build_package(preview, [Selection(1)], target)
    assert not target.exists()


def test_interrupted_write_removes_only_new_archive(reviewed, tmp_path, monkeypatch):
    _, preview = reviewed
    target = tmp_path / "private.zip"
    import fpdb_3_legacy.hh_batch.package as package

    def fail(*_args):
        raise OSError("private failure")

    monkeypatch.setattr(package, "_write_entry", fail)
    with pytest.raises(BatchError, match="package.write_failed"):
        build_package(preview, [Selection(1)], target)
    assert not target.exists()
    target.write_bytes(b"existing")
    with pytest.raises(BatchError):
        build_package(preview, [Selection(1)], target)
    assert target.read_bytes() == b"existing"


def test_cancelled_package_is_not_written(reviewed, tmp_path):
    _, preview = reviewed
    target = tmp_path / "never.zip"
    with pytest.raises(BatchError, match="package.cancelled"):
        build_package(preview, [Selection(1)], target, should_cancel=lambda: True)
    assert not target.exists()
