"""A page of annotations read in bounded statements, and the generation behind it (#976).

The Hand Viewer's compact Annotations column needs four things per hand -- the
favorite mark, the tags it carries, whether it holds a note and its review state --
and the issue is explicit about how: a bounded batch per page, never a query per
row and never a query while painting. These tests pin the statements, the shape of
the answer, and the rule that a read started before an edit cannot overwrite it.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import fields
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.hand_annotation_metadata import AnnotationGeneration, HandAnnotations, shared_tag_ids
from fpdb_3_legacy.hand_bookmarks import REVIEW_REVIEWED, REVIEW_UNREVIEWED, HandBookmarkRepository
from tests.bookmark_db import open_bookmark_db, user_tags
from tests.test_hand_bookmarks import _filtered_ids, _hand_ids


@pytest.fixture
def db(tmp_path: Path) -> Iterator[Database]:
    yield from open_bookmark_db(tmp_path)


def _annotations(repo: HandBookmarkRepository, hand_ids: list[int]) -> dict[int, HandAnnotations]:
    return repo.annotations_for_hand_ids(hand_ids)


def test_a_page_of_annotations_is_read_in_exactly_two_statements(db: Database, monkeypatch) -> None:
    """Whatever the page holds, its annotations cost two statements, not one per row (#976)."""
    ids = _hand_ids(db)
    repo = HandBookmarkRepository(db)
    for hand_id in ids[:4]:
        repo.mark(hand_id)
    repo.create_tag("alice")
    repo.assign_tag(ids[0], "alice")

    def statements_for(page: list[int]) -> list[str]:
        seen: list[str] = []
        real_run = repo._run  # pylint: disable=protected-access

        def counting(statement: str, params: tuple = ()):
            seen.append(statement)
            return real_run(statement, params)

        monkeypatch.setattr(repo, "_run", counting)
        repo.annotations_for_hand_ids(page)
        monkeypatch.undo()
        return seen

    one_row = statements_for([ids[0]])
    whole_page = statements_for(ids)

    assert one_row == ["bookmark_annotations_for_ids", "tag_rows_of_bookmark_ids"]
    assert whole_page == one_row, "the page costs the same two statements however many rows it holds"


def test_sparse_page_reads_only_its_hand_and_bookmark_ids(db: Database, monkeypatch) -> None:
    ids = _hand_ids(db)
    assert len(ids) >= 5
    repo = HandBookmarkRepository(db)
    bookmark_ids: dict[int, int] = {}
    for hand_id in ids:
        bookmark_ids[hand_id] = repo.mark(hand_id).id
    repo.create_tag("page")
    for hand_id in ids:
        repo.assign_tag(hand_id, "page")

    page = [ids[0], ids[2], ids[4]]
    seen: list[tuple[str, tuple]] = []
    real_run = repo._run  # pylint: disable=protected-access

    def counting(statement: str, params: tuple = ()):
        seen.append((statement, params))
        return real_run(statement, params)

    monkeypatch.setattr(repo, "_run", counting)
    found = repo.annotations_for_hand_ids(page)

    assert set(found) == set(page)
    assert seen == [
        ("bookmark_annotations_for_ids", tuple(page)),
        ("tag_rows_of_bookmark_ids", tuple(bookmark_ids[hand_id] for hand_id in page)),
    ]


def test_the_note_is_never_read_only_whether_one_is_there(db: Database) -> None:
    """A cell that shows presence cannot leak the text: the statement and the shape say so."""
    ids = _hand_ids(db)
    repo = HandBookmarkRepository(db)
    repo.mark(ids[0])
    repo.set_note(ids[0], "the river call is thin")
    repo.mark(ids[1])

    found = _annotations(repo, ids)

    assert found[ids[0]].has_note is True
    assert found[ids[1]].has_note is False
    names = {field.name for field in fields(HandAnnotations)}
    assert "note" not in names and "note_text" not in names, "the metadata carries presence, never the text"
    statement = repo._sql["bookmark_annotations_for_ids"]  # pylint: disable=protected-access
    assert "CASE WHEN b.note IS NULL" in statement, "presence is computed in the query"
    assert "b.note," not in statement.replace(" ", ""), "the note column itself is never selected"


def test_the_annotations_name_the_tags_the_review_state_and_the_favorite(db: Database) -> None:
    ids = _hand_ids(db)
    repo = HandBookmarkRepository(db)
    repo.mark(ids[0])
    repo.mark(ids[1])
    repo.create_tag("alice")
    repo.create_tag("bob")
    repo.assign_tag(ids[0], "alice")
    repo.assign_tag(ids[0], "bob")
    repo.set_review_status(ids[0], REVIEW_REVIEWED)

    found = _annotations(repo, ids)

    assert sorted(found) == sorted(ids[:2]), "a hand that is not a favorite has no entry at all"
    assert found[ids[0]].tag_names == ("alice", "bob")
    assert found[ids[0]].reviewed is True
    assert found[ids[1]].tags == () and found[ids[1]].review_status == REVIEW_UNREVIEWED


def test_a_tag_rename_and_a_tag_deletion_reach_the_next_read(db: Database) -> None:
    ids = _hand_ids(db)
    repo = HandBookmarkRepository(db)
    repo.mark(ids[0])
    repo.create_tag("alice")
    repo.assign_tag(ids[0], "alice")
    assert _annotations(repo, ids)[ids[0]].tag_names == ("alice",)

    repo.rename_tag("alice", "river bluff")
    assert _annotations(repo, ids)[ids[0]].tag_names == ("river bluff",), "the row is invalidated by the rename"

    repo.delete_tag("river bluff")
    assert _annotations(repo, ids)[ids[0]].tag_names == (), "a deleted tag leaves the row, not the favorite"
    assert repo.is_marked(ids[0])


def test_a_tag_name_that_is_unicode_or_carries_a_bom_travels_whole(db: Database) -> None:
    """A name copied from a file arrives as it is: the metadata adds no mangling of its own (#976)."""
    ids = _hand_ids(db)
    repo = HandBookmarkRepository(db)
    repo.mark(ids[0])
    repo.create_tag("\ufeffBluff")  # a name copied from a file, byte-order mark and all
    repo.create_tag("Étude — rivière")
    repo.assign_tag(ids[0], "\ufeffBluff")
    repo.assign_tag(ids[0], "Étude — rivière")

    names = _annotations(repo, ids)[ids[0]].tag_names

    assert sorted(names) == sorted(["\ufeffBluff", "Étude — rivière"]), "neither name is folded, split or re-encoded"
    assert {tag.name for tag in user_tags(repo)} == {"\ufeffBluff", "Étude — rivière"}


def test_two_spellings_of_one_tag_name_are_one_tag(db: Database) -> None:
    """A decomposed accent and its composed form are the same tag, so they read back once (#1082)."""
    ids = _hand_ids(db)
    repo = HandBookmarkRepository(db)
    repo.mark(ids[0])
    repo.create_tag("Étude")
    repo.create_tag("E\u0301tude")  # the same name, decomposed

    repo.assign_tag(ids[0], "Étude")
    repo.assign_tag(ids[0], "E\u0301tude")

    assert _annotations(repo, ids)[ids[0]].tag_names == ("Étude",)
    assert {tag.name for tag in user_tags(repo)} == {"Étude"}


def test_combined_filters_leave_exact_ids_and_their_annotations(db: Database) -> None:
    """The population the query describes, then its annotations: ids and counts, not a page."""
    ids = _hand_ids(db)
    repo = HandBookmarkRepository(db)
    for hand_id in ids[:4]:
        repo.mark(hand_id)
    repo.create_tag("alice")
    repo.create_tag("bob")
    alice, bob = _tag_id(repo, "alice"), _tag_id(repo, "bob")
    repo.assign_tag(ids[0], "alice")
    repo.assign_tag(ids[1], "bob")
    repo.assign_tag(ids[2], "alice")
    repo.assign_tag(ids[2], "bob")
    repo.set_review_status(ids[2], REVIEW_REVIEWED)

    any_of = _filtered_ids(db, marked="marked", review="all", tag_ids=[alice, bob], tag_mode="any")
    all_of = _filtered_ids(db, marked="marked", review="all", tag_ids=[alice, bob], tag_mode="all")
    reviewed = _filtered_ids(db, marked="marked", review=REVIEW_REVIEWED, tag_ids=[])
    favourites = _filtered_ids(db, marked="marked", review="all", tag_ids=[])

    assert sorted(any_of) == sorted([ids[0], ids[1], ids[2]]), "any of the tags"
    assert all_of == [ids[2]], "every one of the tags"
    assert reviewed == [ids[2]]
    assert favourites == ids[:4], "the whole bookmarked population, and no duplicate rows from the tag links"

    found = _annotations(repo, all_of)
    assert set(found) == {ids[2]}
    assert found[ids[2]].tag_names == ("alice", "bob")
    assert found[ids[2]].reviewed is True


def test_no_hand_id_names_no_statement(db: Database, monkeypatch) -> None:
    repo = HandBookmarkRepository(db)
    seen: list[str] = []
    monkeypatch.setattr(repo, "_run", lambda statement, params=(): seen.append(statement))

    assert repo.annotations_for_hand_ids([]) == {}
    assert not seen, "no hand id names no statement at all"


def test_shared_tag_ids_is_what_every_selected_hand_carries() -> None:
    assert not shared_tag_ids([]), "no hand carries no tag at all"
    assert shared_tag_ids([(3, 1), (1, 3, 4)]) == (3, 1), "the first hand's order, the shared ids"
    assert not shared_tag_ids([(1,), (2,)]), "hands with no tag in common share nothing"
    assert shared_tag_ids([(5, 7)]) == (5, 7)


def test_a_read_started_before_an_edit_is_stale_and_one_started_after_is_not() -> None:
    generation = AnnotationGeneration()
    token = generation.snapshot()

    assert not generation.stale(token), "nothing happened yet"

    generation.bump()

    assert generation.stale(token), "the edit landed after the read started"
    assert not generation.stale(generation.snapshot()), "a read started now is current"
    assert generation.value == 1


def _tag_id(repo: HandBookmarkRepository, name: str) -> int:
    matches = [tag.id for tag in user_tags(repo) if tag.name == name]
    assert len(matches) == 1, f"the catalogue does not hold exactly one {name!r}"
    return matches[0]
