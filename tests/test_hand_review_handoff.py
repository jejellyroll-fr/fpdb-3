"""Hand favorites to a PreflopAdvisor review (#973, #981)."""

# ruff: noqa: F811
from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from fpdb_3_legacy import hand_review_handoff as ho
from fpdb_3_legacy.hand_bookmarks import REVIEW_REVIEWED, HandBookmarkRepository
from fpdb_3_legacy.hand_review_payload import PAYLOAD_VERSION, SCHEMA, build_hand_review, review_document
from tests.test_hand_bookmarks import _count, _hand_ids, db  # noqa: F401  # pylint: disable=unused-import
from tests.test_hand_review_payload import parse

FIXTURE_NOTE = "private note about the villain, must never leave the database"


@pytest.fixture
def setup(db, legacy_config):  # noqa: F811
    ids = _hand_ids(db)[:6]
    supported = parse(legacy_config, "review/nl_3bet_6max.txt")
    straddle = parse(legacy_config, "holdem/straddle.txt")
    stud = parse(legacy_config, "stud/7stud.txt")
    hands = {ids[0]: supported, ids[1]: straddle, ids[2]: stud, ids[3]: supported, ids[4]: None}
    repo = HandBookmarkRepository(db)
    for hand_id in (ids[0], ids[1], ids[2], ids[4]):
        repo.mark(hand_id)
    repo.set_note(ids[0], FIXTURE_NOTE)
    repo.assign_tag(ids[0], "secret tag")
    repo.set_review_status(ids[0], REVIEW_REVIEWED)
    return db, repo, ids, hands.get


def test_a_supported_favorite_opens_the_same_payload_as_the_existing_review(setup, tmp_path) -> None:
    _db, repo, ids, load = setup
    out = tmp_path / "review.json"

    report = ho.hand_off_favorites(repo, [ids[0]], load, out, generated_at="2026-01-01T00:00:00+00:00")

    assert (report.requested, report.exported, report.left_out) == (1, 1, {})
    document = json.loads(out.read_text(encoding="utf-8"))
    # PreflopAdvisor reads the version 1 preflop document, not the whole-hand one (#448).
    assert (document["schema"], document["version"]) == (SCHEMA, PAYLOAD_VERSION)
    # What the per-hand Solver review dialog writes for the same hand: one builder, no second solver path.
    reference = review_document(
        [build_hand_review(load(ids[0]), fpdb_hand_id=ids[0])], generated_at="2026-01-01T00:00:00+00:00"
    )
    assert document == json.loads(json.dumps(reference))


def test_nothing_a_person_wrote_leaves_the_database(setup, tmp_path) -> None:
    _db, repo, ids, load = setup
    out = tmp_path / "review.json"
    ho.hand_off_favorites(repo, ids, load, out)
    text = out.read_text(encoding="utf-8").lower()
    assert FIXTURE_NOTE not in text and "secret tag" not in text and "reviewed" not in text


def test_only_the_named_favorites_are_considered(setup, tmp_path) -> None:
    _db, repo, ids, load = setup
    report = ho.hand_off_favorites(repo, [ids[0], ids[3], ids[5]], load, tmp_path / "r.json")
    # ids[3] has a supported hand but is not a favorite; ids[5] has no loaded hand at all.
    assert report.exported == 1
    assert report.left_out == {ho.NOT_A_FAVORITE: [ids[3], ids[5]]}


def test_unsupported_and_missing_hands_are_explained_and_stay_favorites(setup, tmp_path) -> None:
    _db, repo, ids, load = setup
    before = {hand: repo.get(hand) for hand in (ids[0], ids[1], ids[2], ids[4])}

    report = ho.hand_off_favorites(repo, [ids[0], ids[1], ids[2], ids[4]], load, tmp_path / "r.json")

    assert report.exported == 1
    assert report.left_out["unsupported_posts"] == [ids[1]]
    assert report.left_out["unsupported_game"] == [ids[2]]
    assert report.left_out[ho.NOT_LOADED] == [ids[4]]
    assert report.left_out_total == 3
    assert {hand: repo.get(hand) for hand in before} == before  # bookmark workflow intact


def test_when_nothing_can_be_described_no_file_is_written(setup, tmp_path) -> None:
    _db, repo, ids, load = setup
    out = tmp_path / "none.json"
    report = ho.hand_off_favorites(repo, [ids[1]], load, out)
    assert report.exported == 0 and not out.exists()
    assert ho.hand_off_favorites(repo, [], load, out).requested == 0


def test_an_existing_file_is_kept_when_every_favorite_is_refused(setup, tmp_path) -> None:
    _db, repo, ids, load = setup
    out = tmp_path / "earlier.json"
    out.write_text("an earlier review", encoding="utf-8")

    report = ho.hand_off_favorites(repo, [ids[1], ids[2]], load, out)

    assert report.exported == 0 and report.left_out_total == 2
    assert out.read_text(encoding="utf-8") == "an earlier review"


def test_review_support_names_the_reason(legacy_config) -> None:
    assert ho.review_support(parse(legacy_config, "review/nl_3bet_6max.txt")) is None
    problem = ho.review_support(parse(legacy_config, "stud/7stud.txt"))
    assert problem is not None and problem.code == "unsupported_game"


def test_exporting_changes_no_hand_and_no_annotation(setup, tmp_path) -> None:
    database, repo, ids, load = setup
    counts = {t: _count(database, t) for t in ("Hands", "HudCache", "HandBookmarks", "HandTags", "HandBookmarkTags")}
    bookmark = repo.get(ids[0])

    ho.hand_off_favorites(repo, ids, load, tmp_path / "r.json")

    assert {t: _count(database, t) for t in counts} == counts
    assert repo.get(ids[0]) == bookmark


def test_the_handoff_has_no_tie_to_the_live_hud() -> None:
    tree = ast.parse(Path(ho.__file__).read_text(encoding="utf-8"))
    imported = {
        node.module if isinstance(node, ast.ImportFrom) else alias.name
        for node in ast.walk(tree)
        if isinstance(node, (ast.Import, ast.ImportFrom))
        for alias in (node.names if isinstance(node, ast.Import) else [None])
    }
    assert not [m for m in imported if m and ("hud" in m.lower() or "PySide6" in m)]
