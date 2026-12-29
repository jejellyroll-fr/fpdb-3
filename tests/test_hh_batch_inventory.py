"""The inventory of a selection of hand histories (#1626)."""

from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path

import pytest

from fpdb_3_legacy.hh_batch import inventory
from fpdb_3_legacy.hh_batch.contracts import InputStatus
from tests.helpers.hh_synthetic import HORSE_TRANSCRIPT

WINAMAX_SUMMARY = "Winamax Poker - Tournament summary : Synthetic(99000002)\nPlayer : Alice\nBuy-In : 0.90€ + 0.10€\n"


def write(path: Path, content: str | bytes = HORSE_TRANSCRIPT) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
    return path


def variant(number: int) -> str:
    """The synthetic transcript with its own tournament number."""
    return HORSE_TRANSCRIPT.replace("9900000001", f"99000001{number:02d}")


def by_name(items) -> dict[str, tuple[InputStatus, str]]:
    return {item.path.name: (item.status, item.reason) for item in items}


def test_nested_folders_repeated_and_overlapping_selections_list_a_file_once(tmp_path: Path) -> None:
    top = write(tmp_path / "in" / "a.txt", variant(1))
    deep = write(tmp_path / "in" / "x" / "y" / "a.txt", variant(2))

    items = inventory.collect_inputs([tmp_path / "in", deep, tmp_path / "in" / "x", tmp_path / "in"])

    assert [item.path for item in items] == [top, deep]
    assert [item.ordinal for item in items] == [1, 2]
    assert [(item.status, item.room) for item in items] == [(InputStatus.SUPPORTED, "PokerStars")] * 2


def test_the_order_of_the_selection_does_not_change_the_result(tmp_path: Path) -> None:
    first = write(tmp_path / "b.txt", variant(1))
    second = write(tmp_path / "a.txt", variant(2))

    assert inventory.collect_inputs([first, second]) == inventory.collect_inputs([second, first])


def test_identical_content_is_a_duplicate_and_case_only_names_are_not(tmp_path: Path) -> None:
    write(tmp_path / "in" / "one.txt")
    write(tmp_path / "in" / "two.txt")
    write(tmp_path / "in" / "d" / "Case.txt", variant(3))
    lower = tmp_path / "in" / "d" / "case.txt"
    case_sensitive = not lower.exists()
    write(lower, variant(4 if case_sensitive else 3))

    items = by_name(inventory.collect_inputs([tmp_path / "in", tmp_path / "in" / "d" / "case.txt"]))

    assert items["one.txt"] == (InputStatus.SUPPORTED, "")
    assert items["two.txt"] == (InputStatus.DUPLICATE, "inventory.duplicate_content")
    assert len(items) == (4 if case_sensitive else 3)


def test_unreadable_empty_unknown_and_untested_inputs_have_reasons(tmp_path: Path) -> None:
    folder = tmp_path / "in"
    write(folder / "empty.txt", b"")
    write(folder / "empty_too.txt", b"\xef\xbb\xbf\r\n")
    write(folder / "notes.txt", "shopping list\n")
    write(folder / "image.bin", b"\x89PNG\r\n\x00\x00\x81\x8d")
    write(folder / "other.txt", "GAME #123456: Holdem NL $1/$2 2024-01-01 00:00:00\n")
    write(folder / "late.txt", "exported by a tool\n\n" + variant(5))
    write(folder / "summary.txt", WINAMAX_SUMMARY)
    write(folder / ".DS_Store", b"\x00\x01")
    if hasattr(os, "mkfifo"):
        os.mkfifo(folder / "pipe.txt")

    items = by_name(inventory.collect_inputs([folder, tmp_path / "gone.txt"]))

    assert items["empty.txt"] == (InputStatus.EMPTY, "inventory.empty")
    assert items["empty_too.txt"] == (InputStatus.EMPTY, "inventory.empty")
    assert items["notes.txt"] == (InputStatus.UNSUPPORTED, "inventory.unknown_format")
    assert items["image.bin"][0] in (InputStatus.UNSUPPORTED, InputStatus.UNREADABLE)
    assert items["other.txt"] == (InputStatus.UNSUPPORTED, "inventory.room_untested")
    assert items["late.txt"] == (InputStatus.SUPPORTED, "inventory.partially_recognised")
    assert items["summary.txt"] == (InputStatus.SUPPORTED, "")
    assert items["gone.txt"] == (InputStatus.UNREADABLE, "inventory.missing")
    assert ".DS_Store" not in items
    if hasattr(os, "mkfifo"):
        assert items["pipe.txt"] == (InputStatus.UNREADABLE, "inventory.not_regular_file")


@pytest.mark.skipif(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0), reason="needs POSIX permissions")
def test_a_file_or_folder_without_permission_is_reported(tmp_path: Path) -> None:
    locked = write(tmp_path / "in" / "locked.txt")
    closed = write(tmp_path / "in" / "closed" / "a.txt", variant(1)).parent
    locked.chmod(0)
    closed.chmod(0)
    try:
        items = by_name(inventory.collect_inputs([tmp_path / "in"]))
    finally:
        locked.chmod(0o600)
        closed.chmod(0o700)

    assert items == {
        "locked.txt": (InputStatus.UNREADABLE, "inventory.unreadable"),
        "closed": (InputStatus.UNREADABLE, "inventory.unreadable"),
    }


def test_the_output_folder_is_not_read_even_when_it_is_inside_the_input(tmp_path: Path) -> None:
    write(tmp_path / "in" / "a.txt")
    output = tmp_path / "in" / "output"
    previous = write(output / "old.txt", variant(1))

    items = by_name(inventory.collect_inputs([tmp_path / "in"], exclude=output))
    chosen = by_name(inventory.collect_inputs([previous], exclude=output))

    assert items == {
        "a.txt": (InputStatus.SUPPORTED, ""),
        "output": (InputStatus.UNSUPPORTED, "inventory.inside_output"),
    }
    assert chosen == {"old.txt": (InputStatus.UNSUPPORTED, "inventory.inside_output")}


@pytest.mark.skipif(os.name == "nt", reason="needs symbolic links")
def test_link_loops_end_and_links_never_widen_the_selection(tmp_path: Path) -> None:
    folder = tmp_path / "in"
    real = write(folder / "a.txt")
    outside = write(tmp_path / "private" / "not_selected.txt", variant(1))
    (folder / "sub").mkdir()
    (folder / "sub" / "back").symlink_to(folder, target_is_directory=True)
    (folder / "alias.txt").symlink_to(real)
    (folder / "elsewhere").symlink_to(outside.parent, target_is_directory=True)
    (folder / "self").symlink_to(folder / "self")
    (folder / "broken.txt").symlink_to(folder / "nothing")

    items = inventory.collect_inputs([folder])

    assert by_name(items) == {
        "a.txt": (InputStatus.SUPPORTED, ""),
        "broken.txt": (InputStatus.UNREADABLE, "inventory.broken_link"),
        "elsewhere": (InputStatus.UNSUPPORTED, "inventory.link_outside_selection"),
        "self": (InputStatus.UNREADABLE, "inventory.broken_link"),
    }
    # The user may still choose a link themselves.
    assert by_name(inventory.collect_inputs([folder / "elsewhere"])) == {
        "not_selected.txt": (InputStatus.SUPPORTED, "")
    }


def test_items_do_not_show_paths_or_fingerprints(tmp_path: Path) -> None:
    write(tmp_path / "Alice_secret" / "a.txt")

    (item,) = inventory.collect_inputs([tmp_path / "Alice_secret"])  # pylint: disable=unbalanced-tuple-unpacking

    assert "Alice" not in repr(item)
    assert item.sha256 not in repr(item)


def test_it_runs_from_a_thread_without_touching_global_state_or_logging_paths(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    from fpdb_3_legacy.Hand import Hand

    write(tmp_path / "Alice_secret" / "a.txt")
    add_player = Hand.addPlayer
    working_directory = os.getcwd()
    found: list = []
    with caplog.at_level(logging.DEBUG):
        thread = threading.Thread(target=lambda: found.extend(inventory.collect_inputs([tmp_path / "Alice_secret"])))
        thread.start()
        thread.join(timeout=60)

    assert [item.room for item in found] == ["PokerStars"]
    assert Hand.addPlayer is add_player
    assert os.getcwd() == working_directory
    assert "Alice" not in caplog.text


def test_capabilities_declare_contributor_support_for_pokerstars_only() -> None:
    capabilities = inventory.room_capabilities()

    assert json.loads(json.dumps(capabilities)) == capabilities
    assert [room for room, profiles in capabilities.items() if profiles["contributor"]["supported"]] == ["PokerStars"]
    assert capabilities["PokerStars"]["contributor"]["languages"] == ["en"]
    assert set(capabilities) == {"PokerStars", "Unibet", "Winamax"}


def test_the_configuration_template_ships_inside_the_package() -> None:
    assert inventory.config_template().is_file()


def test_a_file_growing_after_open_is_rejected_without_an_unbounded_read(tmp_path, monkeypatch):
    source = write(tmp_path / "source.txt", b"1234")
    original_fstat = os.fstat

    def grow_after_stat(fd):
        info = original_fstat(fd)
        with source.open("ab") as stream:
            stream.write(b"567890")
        return info

    monkeypatch.setattr(inventory, "MAX_FILE_SIZE", 8)
    monkeypatch.setattr(os, "fstat", grow_after_stat)
    item = inventory._classify(source, None)  # pylint: disable=protected-access
    assert (item.status, item.reason) == (InputStatus.UNREADABLE, "inventory.source_changed")


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs POSIX FIFOs")
def test_a_file_replaced_by_a_fifo_does_not_block_scan(tmp_path, monkeypatch):
    source = write(tmp_path / "source.txt", b"1234")
    original_open = os.open

    def replace_before_open(path, flags, *args, **kwargs):
        source.unlink()
        os.mkfifo(source)
        return original_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", replace_before_open)
    item = inventory._classify(source, None)  # pylint: disable=protected-access
    assert (item.status, item.reason) == (InputStatus.UNREADABLE, "inventory.not_regular_file")
