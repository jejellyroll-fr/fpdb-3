"""The real stages together, with no double: preview, select one hand, package, save (#1625)."""

from __future__ import annotations

import zipfile
from dataclasses import replace
from pathlib import Path

import pytest
from helpers import hh_synthetic as synthetic

from fpdb_3_legacy.hh_batch import client, contracts, engine, package, policy_pokerstars
from fpdb_3_legacy.hh_batch.contracts import BatchError, BatchOptions, Selection


def _source(tmp_path: Path, text: str) -> Path:
    folder = tmp_path / "in"
    folder.mkdir()
    (folder / synthetic.HORSE_FILENAME).write_text(text, encoding="utf-8")
    return folder


def _preview(folder: Path):
    job = client.BatchJob.start_preview([folder], BatchOptions())
    return job, job.result(120)


def test_only_the_selected_second_hand_leaves_in_the_package(tmp_path: Path) -> None:
    folder = _source(tmp_path, synthetic.HORSE_TRANSCRIPT)
    original = (folder / synthetic.HORSE_FILENAME).read_bytes()
    job, preview = _preview(folder)
    try:
        assert preview.report.ready, [f.code for f in preview.report.files[0].findings]
        assert [entry.hand_ordinal for entry in preview.hands] == [1, 2, 3]
        package = client.BatchJob.start_package(
            preview, [Selection(preview.report.files[0].ordinal, (2,))], tmp_path / "package.zip"
        )
        try:
            package.result(120)
        finally:
            package.close()
    finally:
        job.close()

    with zipfile.ZipFile(tmp_path / "package.zip") as archive:
        hands = [name for name in archive.namelist() if name.startswith("hands/")]
        assert len(hands) == 1
        text = archive.read(hands[0]).decode("utf-8")
    # The second hand is the Hold'em one; neither Stud nor Omaha travels with it.
    assert text.count("PokerStars Hand #") == 1
    assert "HORSE (Hold'em Limit)" in text
    assert "7 Card Stud" not in text
    assert "Omaha" not in text
    for name in synthetic.PLAYERS:
        assert name not in text
    assert synthetic.TOURNAMENT_ID not in text
    assert (folder / synthetic.HORSE_FILENAME).read_bytes() == original


def test_a_blocker_in_the_second_hand_is_reported_as_hand_two(tmp_path: Path) -> None:
    broken = synthetic.HOLDEM_HAND.replace("David: folds\n", "David: folds\nsomething unexpected here\n", 1)
    text = "\n\n\n".join((synthetic.STUD_HI_HAND, broken, synthetic.OMAHA_HILO_HAND)) + "\n\n\n"
    job, preview = _preview(_source(tmp_path, text))
    try:
        report = preview.report
        assert not report.ready
        numbered = {
            finding.hand_ordinal
            for findings in (report.findings, *(result.findings for result in report.files))
            for finding in findings
            if finding.severity is contracts.Severity.BLOCKER and finding.hand_ordinal is not None
        }
        assert numbered == {2}, [(f.code, f.hand_ordinal) for r in report.files for f in r.findings]
        with pytest.raises(BatchError):
            job.save(tmp_path / "saved")
    finally:
        job.close()
    assert not (tmp_path / "saved").exists()


def test_a_club_name_and_a_ticket_name_are_replaced_and_still_validate(tmp_path: Path) -> None:
    hand = (
        synthetic.HOLDEM_HAND.replace("PokerStars Hand #", "PokerStars Home Game Hand #", 1)
        .replace(": Tournament", ": {Synthetic Club} Tournament", 1)
        .replace("*** SUMMARY ***", "Charlie wins a '$11 Synthetic Series' ticket\n*** SUMMARY ***", 1)
    )
    job, preview = _preview(_source(tmp_path, hand + "\n\n\n"))
    try:
        (result,) = preview.report.files
        assert preview.report.ready, [(f.code, dict(f.params)) for f in result.findings]
        text = (preview.staging_dir / "out" / result.output_name).read_text(encoding="utf-8")
    finally:
        job.close()

    assert "{Home Game}" in text and "'Prize' ticket" in text
    assert "Synthetic" not in text


@pytest.mark.parametrize("word", ["Hand", "Rake", "Board", "raises", "100"])
def test_a_player_named_like_a_template_word_can_still_be_packaged(tmp_path: Path, word: str) -> None:
    hand = synthetic.HOLDEM_HAND.replace("David", word)
    job, preview = _preview(_source(tmp_path, hand + "\n\n\n"))
    try:
        (result,) = preview.report.files
        assert preview.report.ready, [(f.code, dict(f.params)) for f in result.findings]
        package = client.BatchJob.start_package(preview, [Selection(result.ordinal, None)], tmp_path / "p.zip")
        try:
            package.result(120)
        finally:
            package.close()
    finally:
        job.close()

    with zipfile.ZipFile(tmp_path / "p.zip") as archive:
        (name,) = [name for name in archive.namelist() if name.startswith("hands/")]
        text = archive.read(name).decode("utf-8")
    assert f": {word} (" not in text
    assert f"\n{word}: " not in text


@pytest.mark.parametrize(
    "change",
    [
        pytest.param(("*** HOLE CARDS ***", "David: sits out\n*** HOLE CARDS ***"), id="sits-out-before-the-deal"),
        pytest.param((": Tournament #", ": TOURNAMENT #"), id="upper-case-header"),
    ],
)
def test_a_line_variant_of_the_client_validates(tmp_path: Path, change: tuple[str, str]) -> None:
    hand = synthetic.HOLDEM_HAND.replace(*change, 1)
    assert hand != synthetic.HOLDEM_HAND
    job, preview = _preview(_source(tmp_path, hand + "\n\n\n"))
    try:
        (result,) = preview.report.files
        assert preview.report.ready, [(f.code, dict(f.params)) for f in result.findings]
    finally:
        job.close()


_TITLE = f"Transcript for Tournament #{synthetic.TOURNAMENT_ID}"


def _archived(hands: str) -> str:
    """The layout of a transcript sent by the room: numbered and indented."""
    blocks = [block for block in hands.split("\n\n\n") if block.strip()]
    numbered = [f"*********** # {n} **************\n" + block for n, block in enumerate(blocks, start=1)]
    return "\n".join(" " + line if line else "" for line in "\n\n\n".join(numbered).split("\n")) + "\n\n\n"


@pytest.mark.parametrize(
    "text",
    [
        pytest.param(_TITLE + "\n\n" + synthetic.HORSE_TRANSCRIPT, id="title"),
        pytest.param(_TITLE + "\n" + synthetic.HORSE_TRANSCRIPT, id="title-without-blank"),
        pytest.param(
            "Requested by: Synthetic Person\n"
            + _TITLE
            + " for Synthetic Person (who@example.com)\n\n"
            + synthetic.HORSE_TRANSCRIPT,
            id="requester",
        ),
        pytest.param(_TITLE + "\n\n" + _archived(synthetic.HORSE_TRANSCRIPT), id="archived"),
    ],
)
def test_a_titled_transcript_is_masked_and_validates(tmp_path: Path, text: str) -> None:
    job, preview = _preview(_source(tmp_path, text))
    try:
        (result,) = preview.report.files
        assert preview.report.ready, [(f.code, dict(f.params)) for f in result.findings]
        assert result.hands == 3
        copy = (preview.staging_dir / "out" / result.output_name).read_text(encoding="utf-8")
    finally:
        job.close()

    assert "Transcript for Tournament #9" in copy
    assert synthetic.TOURNAMENT_ID not in copy
    assert "Synthetic Person" not in copy and "example.com" not in copy
    assert not any(name in copy for name in synthetic.PLAYERS)


@pytest.mark.parametrize("name", ["Requester", "requester", "Requested by"])
def test_a_player_named_like_a_requester_line_keeps_every_action(tmp_path: Path, monkeypatch, name: str) -> None:
    source = _source(tmp_path, _TITLE + "\n\n" + synthetic.HORSE_TRANSCRIPT.replace("Bob", name))
    preview = engine.build_preview([source], BatchOptions(), tmp_path / "faithful")
    (result,) = preview.report.files
    assert preview.report.ready, [(f.code, dict(f.params)) for f in result.findings]
    alias = preview.mapping["names"][name]

    transform = policy_pokerstars.PokerStarsPolicy.transform

    def without_their_actions(self, text, context, file_ordinal):
        output = transform(self, text, context, file_ordinal)
        kept = [line for line in output.text.split("\n") if not line.startswith(f"{alias}:")]
        return replace(output, text="\n".join(kept))

    monkeypatch.setattr(policy_pokerstars.PokerStarsPolicy, "transform", without_their_actions)
    preview = engine.build_preview([source], BatchOptions(), tmp_path / "damaged")

    assert not preview.report.ready


@pytest.mark.parametrize("event", ["XD: has returned", "XD:: sits out"])
def test_a_colon_stays_with_the_player_who_has_one(tmp_path: Path, event: str) -> None:
    text = synthetic.HORSE_TRANSCRIPT.replace("Bob", "XD:").replace("*** SUMMARY ***", f"{event}\n*** SUMMARY ***", 1)
    preview = engine.build_preview([_source(tmp_path, text)], BatchOptions(), tmp_path / "work")

    (result,) = preview.report.files
    assert preview.report.ready, [(f.code, dict(f.params)) for f in result.findings]
    assert "XD" not in preview.mapping["names"]
    copy = (preview.staging_dir / "out" / result.output_name).read_text(encoding="utf-8")
    assert event.replace("XD:", preview.mapping["names"]["XD:"], 1) in copy


def test_a_long_number_between_stars_is_not_a_separator(tmp_path: Path) -> None:
    text = "*** # 0033612345678 ***\n\n" + synthetic.HORSE_TRANSCRIPT
    preview = engine.build_preview([_source(tmp_path, text)], BatchOptions(), tmp_path / "work")

    assert not preview.report.ready


@pytest.mark.parametrize(
    "text",
    [
        pytest.param(_TITLE + "\n\n" + _archived(synthetic.HORSE_TRANSCRIPT), id="archived"),
        pytest.param(
            "".join(
                f"Requested by: Synthetic Person\n{_TITLE}\n\n{part.strip()}\n\n\n"
                for part in synthetic.HORSE_TRANSCRIPT.strip().split("\n\n\n", 1)
            ),
            id="two-transcripts",
        ),
        pytest.param(
            "Requester: Synthetic Person\n" + _TITLE + "\n\n" + synthetic.HORSE_TRANSCRIPT, id="requester-colon"
        ),
    ],
)
@pytest.mark.parametrize("whole", [True, False], ids=["whole", "one-hand"])
def test_a_titled_or_archived_transcript_can_be_packaged(tmp_path: Path, text: str, whole: bool) -> None:
    preview = engine.build_preview([_source(tmp_path, text)], BatchOptions(), tmp_path / "work")
    (result,) = preview.report.files
    assert preview.report.ready, [(f.code, dict(f.params)) for f in result.findings]

    selections = [Selection(result.ordinal, None if whole else (2,))]
    destination = tmp_path / "offer.zip"
    package.build_package(preview, selections, destination)

    with zipfile.ZipFile(destination) as archive:
        members = "".join(archive.read(name).decode("utf-8") for name in archive.namelist())
    assert "Synthetic Person" not in members and synthetic.TOURNAMENT_ID not in members
    assert members.count("*** SUMMARY ***") == (3 if whole else 1)
