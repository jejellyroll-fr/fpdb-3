"""The private handoff package and the privacy report (#1631).

Every hand, name, identifier and path here is invented. The "seeded" values stand
for what must never travel: they are planted in the source paths, the private
mapping and the files lying next to the reviewed outputs, then searched for in
every member of the archive.

Sources and staged outputs are written by the tests, standing for a validated
preview: each source is its output with the seeded originals put back.
The integrity stage is replaced by a small double, except in the one test that
runs the real module when it is present.
"""

# An assertion names the empty value it expects.
# pylint: disable=use-implicit-booleaness-not-comparison,too-many-lines

from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
import os
import socket
import sys
import tempfile
import types
import zipfile
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest

from fpdb_3_legacy.hh_batch import package, report
from fpdb_3_legacy.hh_batch.contracts import (
    BatchError,
    BatchOptions,
    BatchReport,
    FileResult,
    FileState,
    Finding,
    HandEntry,
    InputStatus,
    PreviewResult,
    Profile,
    Progress,
    Selection,
    Severity,
    SourceItem,
)
from tests.helpers.hh_synthetic import HOLDEM_HAND, HORSE_TRANSCRIPT, OMAHA_HILO_HAND, STUD_HI_HAND

INTEGRITY = "fpdb_3_legacy.hh_batch.integrity"
STUD, HOLDEM, OMAHA = (hand + "\n\n\n" for hand in (STUD_HI_HAND, HOLDEM_HAND, OMAHA_HILO_HAND))

REAL_OPPONENT = "SeededRealOpponent"
REAL_HERO = "SeededRealHero"
REAL_HAND_ID = "771177117711"
REAL_TOURNAMENT_ID = "7711000000"
PRIVATE_FOLDER = "seeded-private-folder"
SECRET = "SEEDED-SECRET-TOKEN"
CHAT = "SeededChatLine"

SUMMARY = (
    "PokerStars Tournament #9900000001, No Limit Hold'em\n"
    "Buy-In: $10.00/$1.00 USD\n"
    "2 players\n"
    "Total Prize Pool: $20.00 USD\n"
    "Tournament started 2024/01/15 12:00:00 ET\n"
    "  1: Charlie (Nowhere), $20.00 (100%)\n"
    "  2: Alice (Nowhere),\n"
)


@pytest.fixture(autouse=True)
def private_temp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The work folder of a package goes to a temporary folder of this test only."""
    (tmp_path / "systemp").mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "systemp"))


@pytest.fixture
def validator(monkeypatch):
    """The integrity stage, doubled: records each call and compares the hands."""
    double = types.ModuleType(INTEGRITY)
    double.calls = []
    double.batches = []
    double.findings = []

    def verify_file(before, after, context, *, before_text, after_text, file_ordinal):
        double.calls.append((before, after, context, before_text, after_text, file_ordinal))  # pylint: disable=no-member
        aliases, hand_ids = context.identities.aliases, context.ids.tables["hand"]
        assert [hand_ids.get(hand.handid, hand.handid) for hand in before] == [hand.handid for hand in after]
        assert [[aliases.get(player[1], player[1]) for player in hand.players] for hand in before] == [
            [player[1] for player in hand.players] for hand in after
        ]
        return list(double.findings)  # pylint: disable=no-member

    def verify_batch(files, context):
        del context
        double.batches.append(list(files))  # pylint: disable=no-member
        return []

    double.verify_file = verify_file
    double.verify_batch = verify_batch
    monkeypatch.setitem(sys.modules, INTEGRITY, double)
    return double


def _original(text: str) -> str:
    """The source of a reviewed output: the seeded originals put back."""
    for alias, real in (
        ("Alice", REAL_OPPONENT),
        ("Charlie", REAL_HERO),
        ("88000000000", REAL_HAND_ID[:11]),
        ("9900000001", REAL_TOURNAMENT_ID),
    ):
        text = text.replace(alias, real)
    return text


def _preview(
    tmp_path: Path,
    outputs: dict[str, str | bytes] | None = None,
    *,
    hands: tuple[int, ...] | None = None,
    profile: Profile = Profile.CONTRIBUTOR,
    findings: tuple[Finding, ...] = (),
    states: tuple[FileState, ...] | None = None,
) -> PreviewResult:
    outputs = {"file-1.txt": HORSE_TRANSCRIPT} if outputs is None else outputs
    staging = tmp_path / "staging"
    sources = tmp_path / PRIVATE_FOLDER / "nested"
    (staging / "out").mkdir(parents=True, exist_ok=True)
    sources.mkdir(parents=True, exist_ok=True)
    items, results, fingerprints = [], [], {}
    for number, (name, content) in enumerate(outputs.items(), start=1):
        data = content.encode("utf-8") if isinstance(content, str) else content
        target = staging / "out" / name
        if not Path(name).is_absolute() and ".." not in name:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        source = sources / f"{REAL_HERO} history {number}.txt"
        source.write_bytes(_original(data.decode("utf-8")).encode("utf-8"))
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        items.append(SourceItem(number, source, InputStatus.SUPPORTED, room="PokerStars", sha256=digest))
        fingerprints[number] = hashlib.sha256(data).hexdigest()
        kind = "summary" if data.startswith(b"PokerStars Tournament #") else "transcript"
        count = hands[number - 1] if hands else data.count(b"PokerStars Hand #")
        state = states[number - 1] if states else FileState.VALIDATED
        results.append(FileResult(number, state, name, count, room="PokerStars", kind=kind))
    hand_ids = {f"{REAL_HAND_ID[:11]}{last}": f"88000000000{last}" for last in "123456789"}
    return PreviewResult(
        report=BatchReport(
            profile,
            tuple(results),
            findings,
            masked={"player_names": 2, "hand_ids": 1},
            retained=("cards", "stacks"),
        ),
        items=tuple(items),
        staging_dir=staging,
        mapping={
            # Every player of the sources, those who keep their name included.
            "names": {REAL_OPPONENT: "Alice", REAL_HERO: "Charlie", "Bob": "Bob", "David": "David", "Emma": "Emma"},
            "tokens": {},
            "hand": hand_ids,
            "tournament": {REAL_TOURNAMENT_ID: "9900000001"},
            "table": {f"{REAL_TOURNAMENT_ID} 3": "9900000001 3"},
        },
        options=BatchOptions(profile=profile),
        hero=REAL_HERO,
        output_sha256=fingerprints,
    )


def _rewrite_output(preview: PreviewResult, text: str, number: int = 1, name: str = "file-1.txt") -> PreviewResult:
    """A preview whose reviewed output was this text."""
    data = text.encode("utf-8")
    (preview.staging_dir / "out" / name).write_bytes(data)
    return replace(preview, output_sha256={**preview.output_sha256, number: hashlib.sha256(data).hexdigest()})


def _rewrite_source(preview: PreviewResult, text: str, number: int = 1) -> PreviewResult:
    """A preview whose source was this text."""
    item = preview.items[number - 1]
    item.path.write_bytes(text.encode("utf-8"))
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    items = tuple(replace(other, sha256=digest) if other is item else other for other in preview.items)
    return replace(preview, items=items)


def _build(tmp_path: Path, preview: PreviewResult, selections=None, **kwargs):
    destination = tmp_path / "delivery"
    destination.mkdir(exist_ok=True)
    return package.build_package(preview, selections or [Selection(1)], destination / "handoff.zip", **kwargs)


def _members(path: Path) -> dict[str, bytes]:
    with zipfile.ZipFile(path) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def _refused(tmp_path: Path, preview: PreviewResult, code: str, selections=None, **kwargs) -> BatchError:
    with pytest.raises(BatchError) as caught:
        _build(tmp_path, preview, selections, **kwargs)
    assert caught.value.code == code
    assert list((tmp_path / "delivery").iterdir()) == []
    return caught.value


# --- listing and selection ----------------------------------------------------


def test_list_hands_gives_local_ordinals_and_game_categories(tmp_path) -> None:
    entries = package.list_hands(_preview(tmp_path), 1)

    assert [(entry.file_ordinal, entry.hand_ordinal, entry.game) for entry in entries] == [
        (1, 1, "studhi"),
        (1, 2, "holdem"),
        (1, 3, "omahahilo"),
    ]


def test_the_dialog_can_import_these_modules_without_a_converter() -> None:
    for module in (package, report):
        tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
        names = [node.module for node in tree.body if isinstance(node, ast.ImportFrom)]
        names += [alias.name for node in tree.body if isinstance(node, ast.Import) for alias in node.names]
        assert not [name for name in names if name.startswith("fpdb_3_legacy") and ".hh_batch." not in name]


def test_selected_hands_travel_whole_and_nothing_else(tmp_path, validator) -> None:
    result = _build(tmp_path, _preview(tmp_path), [Selection(1, (2, 1), "M02")])

    members = _members(result.path)
    assert list(members) == ["manifest.json", "hands/file-0001.txt"]
    assert result.entries == tuple(members)
    assert members["hands/file-0001.txt"] == (STUD + HOLDEM).encode()
    assert b"880000000003" not in b"".join(members.values())
    assert result.findings == ()
    assert result.offer_text == ""

    (before, after, context, before_text, after_text, ordinal) = validator.calls[0]
    assert [hand.handid for hand in after] == ["880000000001", "880000000002"]
    assert ordinal == 1
    assert after_text == STUD + HOLDEM
    assert before_text == _original(STUD + HOLDEM)
    assert [hand.handid for hand in before] == [f"{REAL_HAND_ID[:11]}1", f"{REAL_HAND_ID[:11]}2"]
    assert context.identities.hero == REAL_HERO
    assert context.identities.aliases == _preview(tmp_path).mapping["names"]
    assert context.time_shift == timedelta(0)

    manifest = json.loads(members["manifest.json"])
    assert manifest["handling"] == package.HANDLING
    assert manifest["files"] == [
        {
            "name": "hands/file-0001.txt",
            "kind": "hands",
            "whole_file": False,
            "hands": 2,
            "hand_ordinals": [1, 2],
            "games": {"studhi": 1, "holdem": 1},
            "codes": {"M02": [1, 2]},
        },
    ]
    assert set(manifest) == {"schema", "kind", "handling", "profile", "files"}


@pytest.mark.usefixtures("validator")
@pytest.mark.parametrize(
    "prefix,newline",
    [(b"", "\n"), (b"\xef\xbb\xbf", "\r\n")],
    ids=["lf", "bom-crlf"],
)
def test_bytes_of_the_reviewed_copy_are_kept(tmp_path, prefix, newline) -> None:
    content = prefix + HORSE_TRANSCRIPT.replace("\n", newline).encode()
    preview = _preview(tmp_path, {"file-1.txt": content})

    whole = _build(tmp_path, preview)
    assert _members(whole.path)["hands/file-0001.txt"] == content

    last = package.build_package(preview, [Selection(1, (3,))], tmp_path / "delivery" / "last.zip")
    assert _members(last.path)["hands/file-0001.txt"] == prefix + OMAHA.replace("\n", newline).encode()


@pytest.mark.usefixtures("validator")
def test_several_codes_of_one_file_are_counted_once(tmp_path) -> None:
    selections = [Selection(1, (1,), "S01"), Selection(1, (1, 2), "M02")]

    result = _build(tmp_path, _preview(tmp_path), selections, descriptors={"room": "PokerStars"})

    manifest = json.loads(_members(result.path)["manifest.json"])
    assert manifest["files"][0]["hands"] == 2
    assert manifest["files"][0]["codes"] == {"M02": [1, 2], "S01": [1]}
    assert result.offer_text == (
        "M02 · PokerStars · private handoff offered\nS01 · PokerStars · private handoff offered"
    )


@pytest.mark.usefixtures("validator")
@pytest.mark.parametrize(
    "selection,code",
    [
        (Selection(1, (1, 3), "M02"), "package.window_not_consecutive"),
        (Selection(1, (1, 3), "M04"), "package.window_not_consecutive"),
        (Selection(1, (2,), "M02"), "package.window_without_game_change"),
        (Selection(1, (0,)), "package.unknown_hand"),
        (Selection(1, (4,)), "package.unknown_hand"),
        (Selection(1, (True,)), "package.unknown_hand"),
        (Selection(1, ()), "package.empty_selection"),
        (Selection(2), "package.unknown_file"),
        (Selection(1, (1,), "Z99"), "package.invalid_code"),
        (Selection(1, (1,), REAL_OPPONENT), "package.invalid_code"),
    ],
)
def test_a_selection_that_cannot_be_honoured_is_refused(tmp_path, selection, code) -> None:
    _refused(tmp_path, _preview(tmp_path), code, [selection])


@pytest.mark.usefixtures("validator")
def test_a_window_inside_one_game_is_not_a_mixed_window(tmp_path) -> None:
    second = HOLDEM.replace("880000000002", "880000000004")

    _refused(
        tmp_path,
        _preview(tmp_path, {"file-1.txt": HOLDEM + second}),
        "package.window_without_game_change",
        [Selection(1, None, "M02")],
    )


@pytest.mark.usefixtures("validator")
def test_a_long_window_is_kept_and_flagged(tmp_path) -> None:
    hands = [
        (STUD if number % 2 else HOLDEM)
        .replace("880000000001", f"88000000000{number + 1}")
        .replace("880000000002", f"88000000000{number + 1}")
        for number in range(6)
    ]

    result = _build(tmp_path, _preview(tmp_path, {"file-1.txt": "".join(hands)}), [Selection(1, None, "M02")])

    assert [finding.code for finding in result.findings] == ["package.window_longer_than_requested"]
    assert _members(result.path)["hands/file-0001.txt"] == "".join(hands).encode()


@pytest.mark.usefixtures("validator")
def test_no_selection_is_refused(tmp_path) -> None:
    (tmp_path / "delivery").mkdir()

    with pytest.raises(BatchError, match="package.empty_selection"):
        package.build_package(_preview(tmp_path), [], tmp_path / "delivery" / "handoff.zip")


@pytest.mark.usefixtures("validator")
def test_an_incomplete_extraction_is_refused(tmp_path) -> None:
    cut = HORSE_TRANSCRIPT.replace("*** SUMMARY ***\nTotal pot 45 | Rake 0\n", "")

    _refused(tmp_path, _preview(tmp_path, {"file-1.txt": cut}), "package.incomplete_hand", [Selection(1, (1,))])


@pytest.mark.usefixtures("validator")
@pytest.mark.parametrize(
    "heading",
    [
        "a line nobody reviewed\n\n",
        "Transcript for Tournament #9900000001, requested by somebody\n\n",
        "Transcript for Tournament #9900000009\n\n",
        "Requested by: somebody\n\n",
    ],
    ids=["unknown-line", "title-with-a-tail", "another-tournament", "requester"],
)
def test_a_heading_that_was_not_masked_is_refused(tmp_path, heading) -> None:
    preview = _preview(tmp_path, {"file-1.txt": heading + HORSE_TRANSCRIPT})

    _refused(tmp_path, preview, "package.unrecognised_heading")


def _separator(number: int) -> str:
    return f"*********** # {number} **************\n\n"


HEADED_OUTPUT = "Transcript for Tournament #9900000001\n\n" + "".join(
    _separator(number) + hand for number, hand in enumerate((STUD, HOLDEM, OMAHA), start=1)
)
HEADED_SOURCE = f"Requested by: {REAL_HERO}\n" + _original(HEADED_OUTPUT).replace(
    f"#{REAL_TOURNAMENT_ID}\n\n",
    f"#{REAL_TOURNAMENT_ID}, requested by {REAL_HERO} (someone@example.org)\n\n",
    1,
)


def _headed(tmp_path: Path) -> PreviewResult:
    return _rewrite_source(_preview(tmp_path, {"file-1.txt": HEADED_OUTPUT}), HEADED_SOURCE)


def test_a_headed_transcript_is_packaged_whole_with_its_heading(tmp_path, validator) -> None:
    result = _build(tmp_path, _headed(tmp_path))

    assert _members(result.path)["hands/file-0001.txt"] == HEADED_OUTPUT.encode()
    _before, after, _context, before_text, after_text, _ordinal = validator.calls[0]
    assert len(after) == 3
    assert after_text == STUD + HOLDEM + OMAHA
    assert before_text == _original(STUD + HOLDEM + OMAHA)


@pytest.mark.usefixtures("validator")
def test_an_extract_of_a_headed_transcript_holds_hands_only(tmp_path) -> None:
    result = _build(tmp_path, _headed(tmp_path), [Selection(1, (1, 2), "M02")])

    assert _members(result.path)["hands/file-0001.txt"] == (STUD + HOLDEM).encode()


@pytest.mark.usefixtures("validator")
@pytest.mark.parametrize("code", ["M02", "M04"])
def test_a_window_never_spans_two_tournaments(tmp_path, code) -> None:
    other = HOLDEM.replace("Tournament #9900000001", "Tournament #9900000002")

    preview = _preview(tmp_path, {"file-1.txt": STUD + other})

    _refused(tmp_path, preview, "package.window_across_tournaments", [Selection(1, None, code)])


@pytest.mark.usefixtures("validator")
def test_a_hero_who_keeps_their_name_does_not_block_the_package(tmp_path) -> None:
    preview = _preview(tmp_path)
    names = {**preview.mapping["names"], "Emma": "Emma"}
    preview = replace(preview, hero="Emma", mapping={**preview.mapping, "names": names})

    assert _build(tmp_path, preview).path.is_file()


@pytest.mark.usefixtures("validator")
@pytest.mark.parametrize(
    "refusal,code",
    [
        ("save.destination_inside_input", "package.destination_in_input"),
        ("save.destination_unsafe", "package.destination_invalid"),
    ],
)
def test_the_folders_recorded_by_the_staging_stage_are_respected(tmp_path, monkeypatch, refusal, code) -> None:
    def check_destination(preview, destination):
        raise BatchError(refusal)

    double = types.ModuleType("fpdb_3_legacy.hh_batch.staging")
    double.check_destination = check_destination
    monkeypatch.setitem(sys.modules, double.__name__, double)  # pylint: disable=no-member

    _refused(tmp_path, _preview(tmp_path), code)


@pytest.mark.usefixtures("validator")
def test_a_hand_count_that_differs_from_the_preview_is_refused(tmp_path) -> None:
    _refused(tmp_path, _preview(tmp_path, hands=(2,)), "package.hand_count_mismatch")


def test_a_tournament_summary_is_taken_whole_and_compared_without_hands(tmp_path, validator) -> None:
    preview = _preview(tmp_path, {"file-1.txt": HORSE_TRANSCRIPT, "file-2.txt": SUMMARY})

    assert package.list_hands(preview, 2) == []
    result = _build(tmp_path, preview, [Selection(1), Selection(2)])

    assert _members(result.path)["hands/file-0002.txt"] == SUMMARY.encode()
    before, after, _context, before_text, after_text, ordinal = validator.calls[1]
    assert (before, after, ordinal) == ([], [], 2)
    assert before_text == _original(SUMMARY)
    assert after_text == SUMMARY
    assert [check[4] for check in validator.batches[0]] == [1, 2]


@pytest.mark.usefixtures("validator")
def test_a_summary_cannot_be_cut_into_hands(tmp_path) -> None:
    preview = _preview(tmp_path, {"file-1.txt": SUMMARY})

    _refused(tmp_path, preview, "package.extraction_unsupported", [Selection(1, (1,))])


@pytest.mark.usefixtures("validator")
def test_an_unrecognised_format_is_not_packaged(tmp_path) -> None:
    preview = _preview(tmp_path, {"file-1.txt": "something else entirely\n"}, hands=(1,))

    assert package.list_hands(preview, 1) == []
    _refused(tmp_path, preview, "package.format_unsupported")


# --- what may be packaged -----------------------------------------------------


@pytest.mark.usefixtures("validator")
def test_the_developer_fixture_profile_keeps_room_ids_and_is_not_packaged(tmp_path) -> None:
    preview = _preview(tmp_path, profile=Profile.DEVELOPER_FIXTURE)

    _refused(tmp_path, preview, "package.profile_not_packageable")


@pytest.mark.usefixtures("validator")
@pytest.mark.parametrize("severity", [Severity.BLOCKER])
def test_a_batch_with_a_blocker_is_not_packaged(tmp_path, severity) -> None:
    preview = _preview(tmp_path, findings=(Finding("identity.duplicate_hero", severity),))

    _refused(tmp_path, preview, "package.batch_not_ready")


@pytest.mark.usefixtures("validator")
def test_a_rejected_file_blocks_the_batch(tmp_path) -> None:
    preview = _preview(
        tmp_path,
        {"file-1.txt": HORSE_TRANSCRIPT, "file-2.txt": HORSE_TRANSCRIPT},
        states=(FileState.VALIDATED, FileState.REJECTED),
    )

    _refused(tmp_path, preview, "package.batch_not_ready")
    with pytest.raises(BatchError, match="package.file_not_validated"):
        package.list_hands(preview, 2)


@pytest.mark.usefixtures("validator")
def test_only_reviewed_outputs_and_the_manifest_enter_the_archive(tmp_path, monkeypatch) -> None:
    def no_network(*_args, **_kwargs):
        raise AssertionError("the package builder used the network")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    monkeypatch.setattr(socket, "create_connection", no_network)
    monkeypatch.setattr(socket, "getaddrinfo", no_network)
    preview = _preview(tmp_path, {"one/hands.txt": HORSE_TRANSCRIPT, "two/hands.txt": STUD, "three.txt": HOLDEM})
    staging = preview.staging_dir
    for seeded in (
        "out/mapping.json",
        "out/.hidden.txt",
        "out/debug.log",
        "out/one/screenshot.png",
        "out/one/secrets/token.txt",
        "private-mapping.json",
        "out/unreviewed.txt",
    ):
        target = staging / seeded
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(f"{SECRET} {CHAT} {REAL_OPPONENT}\n", encoding="utf-8")
    sources_before = {item.path: item.path.read_bytes() for item in preview.items}

    # The third file is validated but not selected.
    result = _build(tmp_path, preview, [Selection(1, (1,)), Selection(2)])

    members = _members(result.path)
    assert list(members) == ["manifest.json", "hands/file-0001.txt", "hands/file-0002.txt"]
    everything = b"".join(members.values()) + " ".join(members).encode() + result.offer_text.encode()
    for seeded in (SECRET, CHAT, REAL_OPPONENT, REAL_HERO, REAL_HAND_ID, REAL_TOURNAMENT_ID, PRIVATE_FOLDER):
        assert seeded.encode() not in everything
    for leaked in (str(tmp_path), "screenshot", "mapping", "debug", "hidden", preview.items[0].sha256):
        assert leaked.encode() not in everything
    assert b"880000000002" not in everything  # held only by hands left out
    assert result.path.read_bytes().count(PRIVATE_FOLDER.encode()) == 0
    with zipfile.ZipFile(result.path) as archive:
        assert {info.date_time for info in archive.infolist()} == {(1980, 1, 1, 0, 0, 0)}
        assert archive.comment == b""
        assert all(not info.comment and not info.extra for info in archive.infolist())
    assert {item.path: item.path.read_bytes() for item in preview.items} == sources_before
    assert list((tmp_path / "delivery").iterdir()) == [result.path]
    assert not list(Path(tempfile.gettempdir()).glob("package-*"))


@pytest.mark.usefixtures("validator")
@pytest.mark.parametrize(
    "seeded",
    [REAL_OPPONENT, REAL_HAND_ID, REAL_TOURNAMENT_ID, "PATH", "DIGEST"],
)
def test_an_original_left_in_a_reviewed_copy_stops_the_package(tmp_path, seeded) -> None:
    preview = _preview(tmp_path)
    value = {"PATH": str(preview.items[0].path), "DIGEST": preview.items[0].sha256}.get(seeded, seeded)
    preview = _rewrite_output(
        preview,
        HORSE_TRANSCRIPT.replace("Charlie: checks\n", f'Charlie: checks\n{value} said, "hi"\n'),
    )

    error = _refused(tmp_path, preview, "package.private_value_found")
    assert error.params == {"file": 1}


@pytest.mark.usefixtures("validator")
def test_no_category_string_of_another_stage_reaches_the_manifest(tmp_path) -> None:
    preview = _preview(tmp_path)
    leaking = BatchReport(Profile.CONTRIBUTOR, preview.report.files, masked={SECRET: 1}, retained=(REAL_OPPONENT,))

    result = _build(tmp_path, replace(preview, report=leaking))

    everything = b"".join(_members(result.path).values())
    assert SECRET.encode() not in everything
    assert REAL_OPPONENT.encode() not in everything


@pytest.mark.usefixtures("validator")
@pytest.mark.parametrize(
    "name",
    [
        "../escape.txt",
        "one/../../escape.txt",
        "/etc/escape.txt",
        "one\\escape.txt",
        "C:escape.txt",
        ".hidden.txt",
        ".git/escape.txt",
        "mapping.json",
        "debug.log",
        "",
    ],
)
def test_an_unsafe_output_name_is_refused(tmp_path, name) -> None:
    preview = _preview(tmp_path)
    result = FileResult(1, FileState.VALIDATED, name, 3)
    unsafe = BatchReport(Profile.CONTRIBUTOR, (result,))

    _refused(tmp_path, replace(preview, report=unsafe), "package.unsafe_entry")


@pytest.mark.usefixtures("validator")
@pytest.mark.skipif(not hasattr(os, "symlink") or os.name == "nt", reason="needs symlinks")
@pytest.mark.parametrize("linked", ["file", "folder", "out"])
def test_nothing_is_read_through_a_symlink(tmp_path, linked) -> None:
    preview = _preview(tmp_path, {"one/file-1.txt": HORSE_TRANSCRIPT})
    out = preview.staging_dir / "out"
    elsewhere = tmp_path / "elsewhere"
    victim = {"file": out / "one" / "file-1.txt", "folder": out / "one", "out": out}[linked]
    victim.rename(elsewhere)
    victim.symlink_to(elsewhere)

    _refused(tmp_path, preview, "package.unsafe_entry")


@pytest.mark.usefixtures("validator")
def test_a_missing_output_is_refused(tmp_path) -> None:
    preview = _preview(tmp_path)
    (preview.staging_dir / "out" / "file-1.txt").unlink()

    _refused(tmp_path, preview, "package.staged_output_missing")


# --- revalidation -------------------------------------------------------------


def test_a_blocking_integrity_finding_leaves_no_package(tmp_path, validator) -> None:
    validator.findings = [Finding("integrity.seat_changed", Severity.BLOCKER, hand_ordinal=1)]

    error = _refused(tmp_path, _preview(tmp_path), "package.revalidation_failed")

    assert error.params == {"file": 1, "hand": 2, "first": "integrity.seat_changed"}


def test_integrity_warnings_are_reported_in_the_preview_numbering(tmp_path, validator) -> None:
    # The integrity stage counts from 0 within what it was given: the extract.
    validator.findings = [Finding("integrity.note", Severity.WARNING, hand_ordinal=1)]

    result = _build(tmp_path, _preview(tmp_path), [Selection(1, (2, 3))])

    assert result.findings == (Finding("integrity.note", Severity.WARNING, file_ordinal=1, hand_ordinal=3),)


def test_a_blocking_cross_file_finding_leaves_no_package(tmp_path, validator) -> None:
    validator.verify_batch = lambda files, context: [
        Finding("integrity.summary_unmatched", Severity.BLOCKER, file_ordinal=1),
    ]

    error = _refused(tmp_path, _preview(tmp_path), "package.revalidation_failed")

    assert error.params == {"file": 1, "first": "integrity.summary_unmatched"}


def test_a_failing_check_never_quotes_the_hand(tmp_path, validator) -> None:
    def explode(*_args, **_kwargs):
        raise ValueError(f"cannot read {REAL_OPPONENT}")

    validator.verify_file = explode

    error = _refused(tmp_path, _preview(tmp_path), "package.reparse_failed")

    assert REAL_OPPONENT not in repr(error) + repr(error.params)
    assert error.__suppress_context__


@pytest.mark.usefixtures("validator")
def test_a_hand_the_converter_cannot_read_stops_the_package(tmp_path) -> None:
    broken = HORSE_TRANSCRIPT.replace("Table '9900000001 3' 8-max\n", "")

    _refused(tmp_path, _preview(tmp_path, {"file-1.txt": broken}), "package.reparse_failed")


def test_without_the_integrity_stage_nothing_is_packaged(tmp_path, monkeypatch) -> None:
    monkeypatch.setitem(sys.modules, INTEGRITY, None)

    _refused(tmp_path, _preview(tmp_path), "package.validator_unavailable")


def test_the_real_integrity_stage_accepts_an_untouched_extraction(tmp_path) -> None:
    if importlib.util.find_spec(INTEGRITY) is None:
        pytest.skip("the integrity stage is not part of this tree yet")

    result = _build(tmp_path, _preview(tmp_path), [Selection(1, (1, 2), "M02")])

    assert not [finding for finding in result.findings if finding.severity is Severity.BLOCKER]


@pytest.mark.parametrize("with_hands", [True, False], ids=["with-its-hands", "alone"])
def test_the_real_integrity_stage_wants_a_summary_beside_its_hands(tmp_path, with_hands) -> None:
    if importlib.util.find_spec(INTEGRITY) is None:
        pytest.skip("the integrity stage is not part of this tree yet")
    preview = _preview(tmp_path, {"file-1.txt": HORSE_TRANSCRIPT, "file-2.txt": SUMMARY})

    if with_hands:
        assert _build(tmp_path, preview, [Selection(1), Selection(2)]).entries[2] == "hands/file-0002.txt"
    else:
        error = _refused(tmp_path, preview, "package.revalidation_failed", [Selection(2)])
        assert error.params["first"] == "integrity.summary_unmatched"


# --- only what was reviewed ---------------------------------------------------


@pytest.mark.usefixtures("validator")
def test_an_output_changed_since_the_preview_is_not_published(tmp_path) -> None:
    preview = _preview(tmp_path)
    (preview.staging_dir / "out" / "file-1.txt").write_text(STUD + HOLDEM + OMAHA + "\n", encoding="utf-8")

    _refused(tmp_path, preview, "package.output_changed")


@pytest.mark.usefixtures("validator")
def test_an_output_without_a_fingerprint_is_not_published(tmp_path) -> None:
    _refused(tmp_path, replace(_preview(tmp_path), output_sha256={}), "package.output_changed")


@pytest.mark.usefixtures("validator")
@pytest.mark.parametrize("change", ["edited", "removed"])
def test_a_source_changed_since_the_preview_stops_the_package(tmp_path, change) -> None:
    preview = _preview(tmp_path, {"one.txt": HORSE_TRANSCRIPT, "two.txt": STUD})
    source = preview.items[1].path  # not selected: identities are batch-wide
    if change == "edited":
        source.write_bytes(source.read_bytes() + b"\n")
    else:
        source.unlink()

    error = _refused(tmp_path, preview, "package.source_changed")
    assert error.params == {"file": 2}


@pytest.mark.usefixtures("validator")
def test_a_source_that_does_not_line_up_with_its_output_is_refused(tmp_path) -> None:
    preview = _preview(tmp_path)
    shorter = _rewrite_output(preview, STUD + HOLDEM)
    report_ = replace(shorter.report, files=(replace(shorter.report.files[0], hands=2),))

    _refused(tmp_path, replace(shorter, report=report_), "package.source_mismatch")


@pytest.mark.usefixtures("validator")
def test_the_numbering_of_the_preview_is_the_one_selections_use(tmp_path) -> None:
    preview = _preview(tmp_path)
    listed = tuple(HandEntry(1, number, game) for number, game in enumerate(("studhi", "holdem", "omahahilo")))
    preview = replace(preview, hands=listed)

    assert package.list_hands(preview, 1) == list(listed)
    result = _build(tmp_path, preview, [Selection(1, (0, 1), "M02")])

    assert _members(result.path)["hands/file-0001.txt"] == (STUD + HOLDEM).encode()
    assert json.loads(_members(result.path)["manifest.json"])["files"][0]["hand_ordinals"] == [0, 1]


@pytest.mark.usefixtures("validator")
@pytest.mark.parametrize("below", ["", "deeper"])
def test_a_destination_inside_an_input_folder_is_refused(tmp_path, below) -> None:
    preview = _preview(tmp_path)
    folder = preview.items[0].path.parent / below
    folder.mkdir(exist_ok=True)

    with pytest.raises(BatchError, match="package.destination_in_input"):
        package.build_package(preview, [Selection(1)], folder / "handoff.zip")

    assert not (folder / "handoff.zip").exists()


# --- destination, cancellation and interruption -------------------------------


@pytest.mark.usefixtures("validator")
def test_an_existing_destination_is_never_replaced(tmp_path) -> None:
    (tmp_path / "delivery").mkdir()
    existing = tmp_path / "delivery" / "handoff.zip"
    existing.write_bytes(b"mine")

    with pytest.raises(BatchError, match="package.destination_exists"):
        _build(tmp_path, _preview(tmp_path))

    assert existing.read_bytes() == b"mine"


@pytest.mark.usefixtures("validator")
@pytest.mark.parametrize(
    "destination,code",
    [
        ("delivery/handoff.tar", "package.destination_invalid"),
        ("absent/handoff.zip", "package.destination_invalid"),
        ("staging/handoff.zip", "package.destination_invalid"),
        (str(package.REPOSITORY / "handoff.zip"), "package.destination_in_repository"),
    ],
)
def test_a_destination_out_of_bounds_is_refused(tmp_path, destination, code) -> None:
    (tmp_path / "delivery").mkdir()
    target = tmp_path / destination

    with pytest.raises(BatchError, match=code):
        package.build_package(_preview(tmp_path), [Selection(1)], target)

    assert not target.exists()


@pytest.mark.usefixtures("validator")
def test_cancelling_at_any_point_leaves_no_package(tmp_path) -> None:
    preview = _preview(tmp_path, {"file-1.txt": HORSE_TRANSCRIPT, "file-2.txt": STUD})
    selections = [Selection(1), Selection(2)]
    calls = []

    def never() -> bool:
        calls.append(None)
        return False

    (tmp_path / "delivery").mkdir()
    package.build_package(preview, selections, tmp_path / "delivery" / "full.zip", should_cancel=never)
    (tmp_path / "delivery" / "full.zip").unlink()
    total = len(calls)
    assert total >= 6  # before the work, per member, per file and before publication

    for stop in range(1, total + 1):
        seen = []

        def cancel(stop=stop, seen=seen) -> bool:  # pylint: disable=dangerous-default-value
            seen.append(None)
            return len(seen) >= stop

        _refused(tmp_path, preview, "package.cancelled", selections, should_cancel=cancel)
        assert not list(Path(tempfile.gettempdir()).glob("package-*"))


@pytest.mark.usefixtures("validator")
@pytest.mark.parametrize("failing", ["os.fsync", "zipfile.ZipFile.writestr"])
def test_an_interrupted_write_leaves_no_package(tmp_path, monkeypatch, failing) -> None:
    def full_disk(*_args, **_kwargs):
        raise OSError(28, "No space left on device", str(tmp_path / PRIVATE_FOLDER))

    monkeypatch.setattr(failing, full_disk)

    error = _refused(tmp_path, _preview(tmp_path), "package.write_failed")

    assert error.params == {}
    assert error.__suppress_context__


@pytest.mark.usefixtures("validator")
def test_the_package_is_prepared_outside_the_preview_job(tmp_path, monkeypatch) -> None:
    # A killed application takes the package job along, not the preview's one.
    preview = _preview(tmp_path)
    work: list[Path] = []
    write = package._write_archive

    def record(destination, members, check) -> None:
        work.append(destination.parent)
        write(destination, members, check)

    monkeypatch.setattr(package, "_write_archive", record)

    _build(tmp_path, preview)

    assert [folder.parent for folder in work] == [Path(tempfile.gettempdir())]


@pytest.mark.usefixtures("validator")
def test_an_interrupt_during_publication_leaves_no_package(tmp_path, monkeypatch) -> None:
    def interrupt(*_args):
        raise KeyboardInterrupt

    monkeypatch.setattr(package, "_link_new", interrupt)

    with pytest.raises(KeyboardInterrupt):
        _build(tmp_path, _preview(tmp_path))

    assert list((tmp_path / "delivery").iterdir()) == []


@pytest.mark.usefixtures("validator")
@pytest.mark.skipif(os.name == "nt", reason="Windows renames instead of linking")
def test_a_filesystem_without_hard_links_still_publishes(tmp_path, monkeypatch) -> None:
    def unsupported(*_args):
        raise OSError(45, "operation not supported")

    monkeypatch.setattr(os, "link", unsupported)

    result = _build(tmp_path, _preview(tmp_path))

    assert list((tmp_path / "delivery").iterdir()) == [result.path]


@pytest.mark.usefixtures("validator")
def test_progress_names_only_stages_and_ordinals(tmp_path) -> None:
    events: list[Progress] = []

    _build(tmp_path, _preview(tmp_path), progress=events.append)

    assert [(event.stage, event.done, event.total, event.file_ordinal) for event in events] == [
        ("validate", 0, 1, 1),
        ("save", 0, 1, None),
        ("save", 1, 1, None),
    ]


# --- the offer text -----------------------------------------------------------


def test_the_offer_holds_the_code_and_the_approved_descriptors_only() -> None:
    descriptors = {
        "year": "2024",
        "stakes": "low stakes",
        "limit": "FL",
        "format": "tournament",
        "game": "HORSE",
        "room": "PokerStars",
        "language": "English",
    }

    assert package.offer_text("S01", descriptors) == (
        "S01 · PokerStars · HORSE · tournament · FL · low stakes · 2024 · English · private handoff offered"
    )
    assert package.offer_text("M02", {}) == "M02 · private handoff offered"


@pytest.mark.parametrize(
    "key,value",
    [
        ("room", REAL_OPPONENT),
        ("game", "HORSE with " + REAL_OPPONENT),
        ("stakes", REAL_HAND_ID),
        ("stakes", "880000/880000000001"),
        ("stakes", "$10+$1"),
        ("year", "2024/01/15 12:00:00"),
        ("year", "2024\n"),
        ("year", 2024),
        ("language", "/home/alice/histories"),
        ("limit", SECRET),
    ],
)
def test_a_descriptor_outside_the_list_is_refused_without_being_repeated(key, value) -> None:
    with pytest.raises(BatchError) as caught:
        package.offer_text("S01", {key: value})

    assert caught.value.code == "package.descriptor_rejected"
    assert caught.value.params == {"field": key}


def test_an_unknown_descriptor_name_is_not_repeated_either() -> None:
    with pytest.raises(BatchError) as caught:
        package.offer_text("S01", {REAL_OPPONENT: "x"})

    assert caught.value.params == {"field": "unknown"}
    assert REAL_OPPONENT not in str(caught.value)


@pytest.mark.usefixtures("validator")
def test_an_offer_needs_a_case_code(tmp_path) -> None:
    _refused(tmp_path, _preview(tmp_path), "package.offer_needs_code", descriptors={})
    with pytest.raises(BatchError, match="package.invalid_code"):
        package.offer_text("", {})


def test_the_case_codes_are_the_forty_four_of_the_collection() -> None:
    assert len(package.CASE_CODES) == 44
    assert {"S01", "S20", "D01", "D20", "M01", "M04"} <= package.CASE_CODES


# --- the privacy report -------------------------------------------------------


@pytest.mark.usefixtures("tmp_path")
def test_the_privacy_report_states_counts_checks_and_risks() -> None:
    batch = BatchReport(
        Profile.CONTRIBUTOR,
        (
            FileResult(1, FileState.VALIDATED, f"{REAL_HERO}.txt", 3, games=("studhi", "27_3draw", REAL_OPPONENT)),
            FileResult(
                2,
                FileState.REJECTED,
                findings=(Finding("identity.duplicate_hero", Severity.BLOCKER, 2, 4, {"name": REAL_OPPONENT}),),
            ),
            FileResult(3, FileState.SKIPPED),
        ),
        (Finding("privacy.table_name_kept", Severity.WARNING),),
        masked={"player_names": 5},
        retained=("cards",),
    )

    text = report.privacy_report(batch, [Selection(1, (3, 1), "S01"), Selection(3)])

    for expected in (
        package.HANDLING,
        "Not ready",
        "PokerStars English tournament text histories",
        "Files validated: 1",
        "Files rejected: 1",
        "Files skipped: 1",
        "Hands in validated files: 3",
        "- Games: 27_3draw, studhi",
        "- File 1: 2 hand(s): 1, 3 [S01]",
        "- File 3: whole file",
        "- player_names: 5",
        "- cards",
        "- blocker: `identity.duplicate_hero` (file 2, hand 4)",
        "- warning: `privacy.table_name_kept`",
        "Remaining re-identification risks",
        "separate approval",
    ):
        assert expected in text
    assert REAL_HERO not in text
    assert REAL_OPPONENT not in text


def test_the_privacy_report_holds_free_looking_strings_to_their_shape() -> None:
    batch = BatchReport(
        Profile.CONTRIBUTOR,
        findings=(Finding(f"{REAL_OPPONENT} failed", Severity.INFO),),
        masked={REAL_OPPONENT: 1},
        retained=(f"/home/alice/{SECRET}",),
        cancelled=True,
    )

    text = report.privacy_report(batch, [Selection(1, (1,), REAL_OPPONENT)])

    assert REAL_OPPONENT not in text
    assert SECRET not in text
    assert "unrecognised_code" in text
    assert "- other: 1" in text
    assert "Cancelled" in text
