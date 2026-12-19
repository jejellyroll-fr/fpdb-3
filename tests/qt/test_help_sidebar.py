"""The navigation sidebar lists the guide index and drives section navigation (#1132).

The tree is built from the topic registry and the documents, so these cases
monkeypatch ``help_topics.help_topics`` to point at a synthetic docs set they
control, and drive the real ``HelpReader`` widget offscreen. On the base tree
(before #1132) the reader has no ``sidebar``, so every case here is red there.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QTreeWidgetItem

from fpdb_3_legacy import help_reader, help_topics

pytestmark = pytest.mark.qt


def _write(docs: Path, name: str, text: str) -> None:
    (docs / name).write_text(text, encoding="utf-8")


@pytest.fixture
def docs(tmp_path) -> Path:
    """A synthetic docs set: one user guide linking to one developer reference."""
    root = tmp_path / "docs"
    root.mkdir()
    _write(root, "a.md", "# Guide A\n\n## Alpha\n\nSee [the ref](ref.md).\n\n## Beta\n")
    _write(root, "ref.md", "# Reference Doc\n\n## Internals\n")
    return root


@pytest.fixture
def topics() -> tuple[help_topics.HelpTopic, ...]:
    return (help_topics.HelpTopic("a", "Guide A", "a.md"),)


@pytest.fixture
def reader(qtbot, docs, topics, monkeypatch):
    """A reader whose tree is built from the synthetic registry, disposed by qtbot."""
    monkeypatch.setattr(help_topics, "help_topics", lambda: topics)
    monkeypatch.setattr(help_topics, "help_topic", lambda tid: next((t for t in topics if t.id == tid), None))
    window = help_reader.HelpReader(docs)
    qtbot.addWidget(window)
    return window


def _top_titles(reader) -> list[str]:
    return [reader.sidebar.topLevelItem(i).text(0) for i in range(reader.sidebar.topLevelItemCount())]


def _find_section(reader, guide_title: str, section_title: str) -> QTreeWidgetItem | None:
    for i in range(reader.sidebar.topLevelItemCount()):
        top = reader.sidebar.topLevelItem(i)
        if top.text(0) != guide_title:
            continue
        for row in range(top.childCount()):
            child = top.child(row)
            if child.text(0) == section_title:
                return child
    return None


def test_sidebar_lists_each_user_guide_once(reader) -> None:
    titles = _top_titles(reader)
    assert titles.count("Guide A") == 1
    assert "Guide A" in titles


def test_sidebar_distinguishes_advanced_references(reader) -> None:
    titles = _top_titles(reader)
    assert "Reference" in titles, titles
    assert titles.index("Reference") > titles.index("Guide A")  # guides first, references after
    group = reader.sidebar.topLevelItem(titles.index("Reference"))
    assert [group.child(i).text(0) for i in range(group.childCount())] == ["Reference Doc"]


def test_sidebar_shows_sections_for_an_installed_guide(reader) -> None:
    section = _find_section(reader, "Guide A", "Alpha")
    assert section is not None
    data = section.data(0, Qt.ItemDataRole.UserRole)
    assert data["anchor"] == "alpha"


def test_sidebar_marks_a_missing_guide_not_installed(qtbot, docs, monkeypatch) -> None:
    topics = (help_topics.HelpTopic("a", "Guide A", "a.md"), help_topics.HelpTopic("gone", "Gone", "gone.md"))
    monkeypatch.setattr(help_topics, "help_topics", lambda: topics)
    window = help_reader.HelpReader(docs)
    qtbot.addWidget(window)
    titles = _top_titles(window)
    gone = window.sidebar.topLevelItem(titles.index("Gone"))
    assert not (gone.flags() & Qt.ItemFlag.ItemIsEnabled), "a missing guide must be disabled"
    assert gone.childCount() == 0, "a missing guide shows no sections"


def test_clicking_a_section_scrolls_to_its_anchor(reader, qtbot) -> None:
    reader.show()  # the scroll needs a laid-out window
    qtbot.wait(20)
    reader._open_tree_target(reader._docs_dir / "a.md", "", "a")  # open the guide first
    qtbot.wait(20)
    section = _find_section(reader, "Guide A", "Beta")
    assert section is not None
    reader._on_tree_clicked(section)
    qtbot.wait(20)
    assert reader._current_anchor == "beta"
    assert reader._current_path.name == "a.md"


def test_a_section_change_records_a_stop_so_back_restores_the_section_left(reader, qtbot) -> None:
    """Changing section inside the current guide must move the history stop.

    Review on #1227: opening Alpha from another guide, clicking Beta in the
    tree, then following a reference left the recorded fragment as Alpha, so
    Back restored Alpha instead of Beta -- the section the reader had left.
    """
    reader.show()  # the scroll needs a laid-out window
    qtbot.wait(20)
    reader._open_tree_target(reader._docs_dir / "ref.md", "", None)
    qtbot.wait(20)
    reader._open_tree_target(reader._docs_dir / "a.md", "alpha", "a")  # arrive on Alpha from another guide
    qtbot.wait(20)
    assert reader._current_anchor == "alpha"

    section = _find_section(reader, "Guide A", "Beta")
    assert section is not None
    reader._on_tree_clicked(section)  # same document, another section
    qtbot.wait(20)
    assert reader._current_anchor == "beta"

    reader._open_tree_target(reader._docs_dir / "ref.md", "", None)  # leave for the reference
    qtbot.wait(20)
    reader.go_back()
    qtbot.wait(20)

    assert reader._current_path.name == "a.md"
    assert reader._current_anchor == "beta", "Back must restore the section left, not the stale first anchor"


def test_clicking_a_guide_shows_that_document(reader, qtbot) -> None:
    reader.show()
    qtbot.wait(20)
    top = reader.sidebar.topLevelItem(_top_titles(reader).index("Guide A"))
    reader._on_tree_clicked(top)
    qtbot.wait(20)
    assert reader._current_path is not None and reader._current_path.name == "a.md"
    assert reader.topic_id == "a"


def test_selection_syncs_on_contextual_open_without_recursion(reader, qtbot) -> None:
    reader.show_topic("a")
    qtbot.wait(20)
    current = reader.sidebar.currentItem()
    assert current is not None and current.text(0) == "Guide A"


def test_selection_syncs_on_back_and_forward(reader, qtbot) -> None:
    reader.show()
    qtbot.wait(20)
    # open the guide, then a reference, then step back
    reader._open_tree_target(reader._docs_dir / "a.md", "", "a")
    qtbot.wait(10)
    reader._open_tree_target(reader._docs_dir / "ref.md", "", None)
    qtbot.wait(10)
    reader.go_back()
    qtbot.wait(20)
    assert reader._current_path.name == "a.md"
    current = reader.sidebar.currentItem()
    assert current is not None and current.text(0) == "Guide A"


def test_keyboard_activation_navigates(reader, qtbot) -> None:
    reader.show()
    qtbot.wait(20)
    top = reader.sidebar.topLevelItem(_top_titles(reader).index("Guide A"))
    reader.sidebar.setCurrentItem(top)
    reader.sidebar.itemActivated.emit(top, 0)  # Enter on the focused item
    qtbot.wait(20)
    assert reader._current_path is not None and reader._current_path.name == "a.md"


def test_an_empty_catalog_shows_an_empty_tree_without_crashing(qtbot, tmp_path, monkeypatch) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setattr(help_topics, "help_topics", lambda: ())
    window = help_reader.HelpReader(empty)
    qtbot.addWidget(window)
    assert window.sidebar.topLevelItemCount() == 0


def test_a_narrow_window_can_collapse_the_sidebar(reader, qtbot) -> None:
    reader.show()
    qtbot.wait(20)
    splitter = reader.sidebar.parentWidget()
    assert splitter is not None
    splitter.setSizes([0, 800])
    qtbot.wait(10)
    assert reader.sidebar.width() == 0, "the splitter must let a narrow window hide the tree"
