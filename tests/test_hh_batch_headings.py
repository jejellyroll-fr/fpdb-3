"""Transcript headings, event lines and separators, through the whole preview (#1628, #1629)."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from helpers import hh_synthetic as synthetic

from fpdb_3_legacy.hh_batch import client, engine, policy_pokerstars
from fpdb_3_legacy.hh_batch.contracts import BatchOptions


def _source(tmp_path: Path, text: str) -> Path:
    folder = tmp_path / "in"
    folder.mkdir()
    (folder / synthetic.HORSE_FILENAME).write_text(text, encoding="utf-8")
    return folder


def _preview(folder: Path):
    job = client.BatchJob.start_preview([folder], BatchOptions())
    return job, job.result(120)


@pytest.mark.parametrize(
    "text",
    [
        pytest.param(synthetic.TRANSCRIPT_TITLE + "\n\n" + synthetic.HORSE_TRANSCRIPT, id="title"),
        pytest.param(synthetic.TRANSCRIPT_TITLE + "\n" + synthetic.HORSE_TRANSCRIPT, id="title-without-blank"),
        pytest.param(
            "Requested by: Synthetic Person\n"
            + synthetic.TRANSCRIPT_TITLE
            + " for Synthetic Person (who@example.com)\n\n"
            + synthetic.HORSE_TRANSCRIPT,
            id="requester",
        ),
        pytest.param(
            synthetic.TRANSCRIPT_TITLE + "\n\n" + synthetic.archived(synthetic.HORSE_TRANSCRIPT), id="archived"
        ),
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
    source = _source(tmp_path, synthetic.TRANSCRIPT_TITLE + "\n\n" + synthetic.HORSE_TRANSCRIPT.replace("Bob", name))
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
