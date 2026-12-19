"""The guide navigation tree is built from the registry and the documents (#1132).

These cases are Qt-free: the model is computed from ``help_topics`` and the
Markdown files, so it is tested without a desktop. Synthetic documents are built
in ``tmp_path`` so the assertions do not depend on a guide's wording, and the
real ``docs/`` set is used for the registry-shaped cases.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from fpdb_3_legacy import help_index, help_topics

DOCS = Path(__file__).resolve().parent.parent / "docs"


def _write(root: Path, name: str, text: str) -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _topic(topic_id: str, filename: str) -> help_topics.HelpTopic:
    return help_topics.HelpTopic(topic_id, topic_id.title(), filename)


# --- slug rule ---------------------------------------------------------------


def test_slugify_lowercases_and_hyphenates() -> None:
    assert help_index.slugify("The Basics") == "the-basics"
    assert help_index.slugify("Cash and tournaments") == "cash-and-tournaments"


def test_slugify_keeps_accents_and_drops_punctuation() -> None:
    assert help_index.slugify("Déjà vu!") == "déjà-vu"
    assert help_index.slugify("What is applied: the chips") == "what-is-applied-the-chips"


def test_slugify_matches_the_link_checker_rule() -> None:
    """The tree's anchors must be the anchors #1129 validates; guard the drift."""
    from tools import check_docs_links as checker

    for heading in ("The basics", "Déjà vu!", "Cash and tournaments", "A  b", "Presets fpdb ships with"):
        assert help_index.slugify(heading) == checker.slugify(heading), heading


# --- sections ----------------------------------------------------------------


def test_sections_of_reads_headings_with_levels(tmp_path) -> None:
    guide = _write(tmp_path, "g.md", "# Title\n\n## Alpha\n\ntext\n\n### Deep\n\n## Beta\n")
    sections = help_index.sections_of(guide)
    assert [(s.title, s.level) for s in sections] == [("Title", 1), ("Alpha", 2), ("Deep", 3), ("Beta", 2)]
    assert [s.anchor for s in sections] == ["title", "alpha", "deep", "beta"]


def test_sections_of_numbers_duplicate_headings_like_github(tmp_path) -> None:
    guide = _write(tmp_path, "g.md", "## Repeat\n\n## Repeat\n\n## Repeat\n")
    assert [s.anchor for s in help_index.sections_of(guide)] == ["repeat", "repeat-1", "repeat-2"]


def test_sections_of_ignores_headings_inside_fences(tmp_path) -> None:
    guide = _write(tmp_path, "g.md", "# Real\n\n```\n## Not a heading\n```\n\n## Actual\n")
    assert [s.title for s in help_index.sections_of(guide)] == ["Real", "Actual"]


def test_sections_of_a_missing_file_is_empty(tmp_path) -> None:
    assert not help_index.sections_of(tmp_path / "absent.md")


# --- user guides -------------------------------------------------------------


def test_user_guides_follow_registry_order(tmp_path) -> None:
    topics = [_topic("b", "b.md"), _topic("a", "a.md")]
    _write(tmp_path, "a.md", "# A\n")
    _write(tmp_path, "b.md", "# B\n")
    guides = help_index.user_guides(tmp_path, topics)
    assert [g.topic_id for g in guides] == ["b", "a"]
    assert all(g.landing for g in guides)


def test_user_guides_marks_a_missing_file_not_installed(tmp_path) -> None:
    topics = [_topic("present", "present.md"), _topic("absent", "absent.md")]
    _write(tmp_path, "present.md", "# Present\n\n## Section\n")
    guides = {g.topic_id: g for g in help_index.user_guides(tmp_path, topics)}
    assert guides["present"].installed and guides["present"].sections
    absent = guides["absent"]
    assert not absent.installed and absent.sections == ()


def test_user_guides_populates_sections_for_installed_guides(tmp_path) -> None:
    topics = [_topic("g", "g.md")]
    _write(tmp_path, "g.md", "# G\n\n## One\n\n## Two\n")
    (guide,) = help_index.user_guides(tmp_path, topics)
    assert [s.title for s in guide.sections] == ["G", "One", "Two"]


def test_the_real_registry_resolves_against_the_real_docs() -> None:
    guides = help_index.user_guides(DOCS, help_topics.help_topics())
    assert len(guides) == len(help_topics.help_topics())
    assert all(g.installed for g in guides), [g.topic_id for g in guides if not g.installed]
    assert all(g.sections for g in guides)


# --- references and advanced references --------------------------------------


def test_references_of_skips_remote_anchors_images_and_non_markdown(tmp_path) -> None:
    guide = _write(
        tmp_path,
        "g.md",
        "# G\n\n"
        "[local](other.md) [anchor](#section) [remote](https://x.test/y.md) "
        "![img](pic.png) [code](notes.txt) [frag](other.md#sec)\n",
    )
    _write(tmp_path, "other.md", "# Other\n")
    targets = list(help_index.references_of(guide))
    assert targets == [(tmp_path / "other.md").resolve(), (tmp_path / "other.md").resolve()]


def test_references_of_does_not_follow_links_written_as_code(tmp_path) -> None:
    guide = _write(tmp_path, "g.md", "# G\n\n`[example](ghost.md)`\n\n```\n[also](ghost2.md)\n```\n")
    assert not list(help_index.references_of(guide))


def test_advanced_references_finds_linked_developer_docs(tmp_path) -> None:
    topics = [_topic("g", "g.md")]
    _write(tmp_path, "g.md", "# G\n\nSee [the engine](query-engine.md).\n")
    _write(tmp_path, "query-engine.md", "# Query Engine\n\n## Internals\n")
    refs = help_index.advanced_references(tmp_path, topics)
    assert [r.title for r in refs] == ["Query Engine"]
    assert all(not r.landing for r in refs)
    assert [s.title for s in refs[0].sections] == ["Query Engine", "Internals"]


def test_advanced_references_excludes_the_user_guides_themselves(tmp_path) -> None:
    topics = [_topic("a", "a.md"), _topic("b", "b.md")]
    _write(tmp_path, "a.md", "# A\n\n[go](b.md)\n")
    _write(tmp_path, "b.md", "# B\n")
    assert not help_index.advanced_references(tmp_path, topics)


def test_advanced_references_walks_transitively_but_stays_inside_docs(tmp_path) -> None:
    topics = [_topic("g", "g.md")]
    _write(tmp_path, "g.md", "# G\n\n[one](sub/one.md) [out](../outside.md)\n")
    _write(tmp_path, "sub/one.md", "# One\n\n[two](two.md)\n")
    _write(tmp_path, "sub/two.md", "# Two\n")
    _write(tmp_path.parent, "outside.md", "# Outside\n")
    refs = help_index.advanced_references(tmp_path, topics)
    titles = {r.title for r in refs}
    assert titles == {"One", "Two"}, titles
    assert all(r.path.is_relative_to(tmp_path.resolve()) for r in refs)


def test_advanced_references_handles_a_cycle_without_looping(tmp_path) -> None:
    topics = [_topic("g", "g.md")]
    _write(tmp_path, "g.md", "# G\n\n[x](x.md)\n")
    _write(tmp_path, "x.md", "# X\n\n[g](g.md) [x](x.md)\n")
    refs = help_index.advanced_references(tmp_path, topics)
    assert [r.title for r in refs] == ["X"]


def test_advanced_references_on_the_real_docs_are_distinct_from_the_guides() -> None:
    topics = help_topics.help_topics()
    refs = help_index.advanced_references(DOCS, topics)
    guide_paths = {(DOCS / t.filename).resolve() for t in topics}
    assert refs, "the real guides link to developer references"
    assert all(r.path.resolve() not in guide_paths for r in refs)
    assert all(not r.landing for r in refs)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))


# --- section bodies for search (#1133) ----------------------------------------


def test_section_bodies_agree_with_sections_of_on_every_shipped_guide() -> None:
    """The search sections are the tree's sections, on the real docs set (#1133)."""
    guides = sorted(DOCS.rglob("*.md")) + sorted(DOCS.rglob("*.markdown"))
    assert guides, "the shipped docs set must be present"
    for path in guides:
        expected = help_index.sections_of(path)
        pairs = help_index.section_bodies(path)
        assert [pair[0] for pair in pairs] == list(expected), path.name


def test_section_bodies_keep_the_markdown_between_headings(tmp_path) -> None:
    path = _write(
        tmp_path,
        "guide.md",
        "# Title\n\nintro text\n\n## Alpha\n\nalpha body\n\n## Beta\n\nbeta body\n",
    )
    pairs = help_index.section_bodies(path)
    assert [section.anchor for section, _ in pairs] == ["title", "alpha", "beta"]
    bodies = {section.anchor: body for section, body in pairs}
    assert "intro text" in bodies["title"]
    assert "alpha body" in bodies["alpha"]
    assert "beta body" in bodies["beta"]
    assert "alpha body" not in bodies["beta"]


def test_section_bodies_skip_headings_inside_fenced_code(tmp_path) -> None:
    path = _write(
        tmp_path,
        "guide.md",
        "# Title\n\n```\n## not a section\n```\n\n## Real\n\nbody\n",
    )
    pairs = help_index.section_bodies(path)
    anchors = [section.anchor for section, _ in pairs]
    assert anchors == [section.anchor for section in help_index.sections_of(path)]
    assert anchors == ["title", "real"]


def test_section_bodies_number_duplicate_headings_like_sections_of(tmp_path) -> None:
    path = _write(tmp_path, "guide.md", "# T\n\n## Repeat\n\none\n\n## Repeat\n\ntwo\n")
    pairs = help_index.section_bodies(path)
    assert [section.anchor for section, _ in pairs] == ["t", "repeat", "repeat-1"]
    assert [section.anchor for section, _ in pairs] == [s.anchor for s in help_index.sections_of(path)]


def test_section_bodies_of_a_missing_file_are_empty(tmp_path) -> None:
    assert not help_index.section_bodies(tmp_path / "absent.md")
