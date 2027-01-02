"""Exercise review edits in real cash and tournament viewers on synthetic hands."""

import pytest

from fpdb_3_legacy.hand_bookmarks import REVIEW_REVIEWED, HandBookmarkRepository
from tests.test_stars_room_boundaries_2163 import history
from tools.hand_review_certification.harness import create_viewer, no_dialogs, no_empty_state
from tools.hand_review_certification.operations import rendered_hand_ids, set_filter

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


def _tournament_history(number):
    source = history("PokerStars", number)
    header = "Hold'em No Limit ($0.05/$0.10 USD) -"
    assert source.count(header) == 1
    return source.replace(header, "Tournament #987654321, $5.50+$0.50 USD Hold'em No Limit - Level I (10/20) -")


def _seed_reviews(kind, tmp_path, importer, fresh_db):
    cash = [history("PokerStars", n) for n in range(1001, 1005)]
    tourney = [_tournament_history(n) for n in range(2001, 2005)]
    source = tmp_path / "synthetic.txt"
    source.write_text("\n".join(cash + tourney), encoding="utf-8")
    assert importer.addImportFile(str(source))
    assert importer.runImport()[0] == 8
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id,siteHandNo FROM Hands ORDER BY siteHandNo")
    ids = dict((number, hand_id) for hand_id, number in cursor.fetchall())
    cursor.close()
    numbers = range(1001, 1005) if kind == "cash" else range(2001, 2005)
    hands = [ids[n] for n in numbers]
    repo = HandBookmarkRepository(fresh_db)
    for hand in hands[:3]:
        repo.mark(hand)
    repo.set_tags(hands[0], ["Study", "Turn"])
    repo.set_tags(hands[1], ["Study"])
    repo.set_tags(hands[2], ["Turn"])
    repo.set_review_status(hands[1], REVIEW_REVIEWED)
    tags = {tag.name: tag.id for tag in repo.list_tags()}
    return hands, repo, tags


@pytest.mark.parametrize("kind", ["cash", "tournament"])
def test_review_edits_update_filtered_population(kind, tmp_path, importer, fresh_db, legacy_config, qtbot):
    hands, repo, tags = _seed_reviews(kind, tmp_path, importer, fresh_db)

    viewer, module = create_viewer(kind, legacy_config, fresh_db, 2)
    qtbot.addWidget(viewer)
    viewer.page_size = 2
    with no_dialogs(module), no_empty_state(module):
        set_filter(viewer, {"state": "favorites", "tags": (), "mode": "any"})
        viewer.loadHands(None)
        assert set(viewer.all_handids) == set(hands[:3])
        assert len(rendered_hand_ids(viewer)) == 2
        if kind == "cash":
            assert viewer.render_page(1)
        else:
            assert viewer._show_tourney_page(1)
        viewer._select_hand_row(hands[2])
        assert hands[2] in rendered_hand_ids(viewer)
        set_filter(viewer, {"state": "all", "tags": (tags["Study"], tags["Turn"]), "mode": "any"})
        viewer.loadHands(None)
        assert set(viewer.all_handids) == set(hands[:3])
        set_filter(viewer, {"state": "all", "tags": (tags["Study"], tags["Turn"]), "mode": "all"})
        viewer.loadHands(None)
        assert set(viewer.all_handids) == {hands[0]}
        set_filter(viewer, {"state": "to_review", "tags": (tags["Study"],), "mode": "any"})
        viewer.loadHands(None)
        assert set(viewer.all_handids) == {hands[0]}
        assert viewer.displayed_hand_ids() == [hands[0]]
        repo.set_review_status(hands[0], REVIEW_REVIEWED)
        viewer._on_annotations_changed(hands[0])
        assert viewer.all_handids == []
        assert viewer.displayed_hand_ids() == []
        set_filter(viewer, {"state": "reviewed", "tags": (tags["Study"], tags["Turn"]), "mode": "all"})
        viewer.loadHands(None)
        assert set(viewer.all_handids) == {hands[0]}
        assert set(viewer.displayed_hand_ids()) == {hands[0]}
        assert set(viewer.annotation_column.tag_ids(hands[0])) == {tags["Study"], tags["Turn"]}


@pytest.mark.parametrize("kind", ["cash", "tournament"])
def test_review_controls_apply_tag_draft_once(kind, tmp_path, importer, fresh_db, legacy_config, qtbot, monkeypatch):
    hands, _repo, tags = _seed_reviews(kind, tmp_path, importer, fresh_db)
    viewer, module = create_viewer(kind, legacy_config, fresh_db, 2)
    qtbot.addWidget(viewer)
    loads = []
    load = viewer.loadHands

    def count_loads(*args):
        loads.append(args)
        return load(*args)

    monkeypatch.setattr(viewer, "loadHands", count_loads)
    with no_dialogs(module), no_empty_state(module):
        viewer.review_bar.buttons["favorites"].click()
        assert set(viewer.all_handids) == set(hands[:3])
        assert len(loads) == 1
        viewer.flag_tags.tagToggled.emit(tags["Study"], True)
        viewer.flag_tags.tagToggled.emit(tags["Turn"], True)
        viewer.flag_tags.modeChanged.emit("all")
        assert len(loads) == 1
        assert viewer.review_filter.applied.tag_ids == ()
        viewer.flag_tags.popupOpenChanged.emit(False)
        assert len(loads) == 2
        assert set(viewer.all_handids) == {hands[0]}
        viewer.review_bar.buttons["reviewed"].click()
        assert viewer.all_handids == []
        assert len(loads) == 3
