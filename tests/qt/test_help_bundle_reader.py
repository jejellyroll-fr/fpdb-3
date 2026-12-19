"""The reader reads the staged bundle in packaged builds (#1224).

#1128's ``BundleResolver`` locates the help bundle from a source checkout or a
packaged layout, independent of the working directory. These cases wire it into
the real Qt reader and check what a player would see: a source checkout keeps
reading ``docs/``, a packaged build reads the staged bundle whatever the
working directory is, a topic the bundle does not carry shows the "not
installed" page with the release-pinned published URL rather than the moving
branch, and the sidebar trusts the manifest over the directory listing.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import Qt, QUrl

from fpdb_3_legacy import help_manifest, help_reader, help_topics

pytestmark = pytest.mark.qt

MARKER = "STAGED-BUNDLE-MARKER-1224"
REVISION = "v9.9.9"
_REPOSITORY = help_topics.DOCS_URL.rsplit("/blob/", 1)[0]


class _Recorder:
    """Stands in for the desktop, so a test never opens a real browser."""

    def __init__(self) -> None:
        self.opened: list[str] = []

    def __call__(self, url: QUrl) -> bool:
        self.opened.append(url.toString())
        return True


@pytest.fixture
def recorder() -> _Recorder:
    return _Recorder()


def _write_docs(root: Path, guides: dict[str, str]) -> Path:
    """A docs directory carrying *guides* (filename -> markdown)."""
    docs = root / "docs"
    docs.mkdir(parents=True)
    for filename, text in guides.items():
        (docs / filename).write_text(text, encoding="utf-8")
    return docs


def _stage(root: Path, docs: Path) -> Path:
    """Stage a bundle under *root*/help from *docs*, pinned to *REVISION*."""
    manifest = help_manifest.build_manifest(docs, help_topics.TOPICS, version="test", revision=REVISION)
    return help_manifest.stage_bundle(manifest, docs, root / help_manifest.BUNDLE_DIRNAME)


def _use_bundle(monkeypatch, staged_root: Path) -> None:
    """Make discovery find only the staged bundle, as a packaged build would."""
    monkeypatch.setattr(help_manifest, "candidate_bundle_roots", lambda: [staged_root])


def test_a_source_checkout_keeps_reading_its_docs_directory(tmp_path, qtbot, recorder) -> None:
    """A resolver over a plain docs/ tree reads it, unpackaged, like today."""
    _write_docs(tmp_path, {"filters.md": f"# Filters\n\n{MARKER} source checkout.\n"})
    resolver = help_manifest.BundleResolver(roots=[tmp_path])
    assert resolver.found and not resolver.packaged

    window = help_reader.HelpReader(resolver=resolver, opener=recorder)
    qtbot.addWidget(window)
    assert window.show_topic("filters")
    qtbot.wait(20)

    assert MARKER in window.browser.toPlainText()
    assert window._docs_dir == resolver.docs_dir  # noqa: SLF001 - test driving the reader


def test_a_packaged_build_reads_the_staged_bundle_whatever_the_cwd(tmp_path, qtbot, recorder, monkeypatch) -> None:
    """Discovery, not the working directory, decides what a build reads (#1224)."""
    docs = _write_docs(tmp_path / "src", {"filters.md": f"# Filters\n\n{MARKER} staged bundle.\n"})
    staged_root = tmp_path / "pkg"
    _stage(staged_root, docs)
    _use_bundle(monkeypatch, staged_root)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)

    window = help_reader.HelpReader(opener=recorder)  # the production default
    qtbot.addWidget(window)
    assert window.show_topic("filters")
    qtbot.wait(20)

    assert MARKER in window.browser.toPlainText(), "the reader must read the staged bundle, not the repo docs"
    assert window._resolver is not None and window._resolver.packaged  # noqa: SLF001


def test_a_topic_the_bundle_does_not_carry_shows_the_pinned_published_url(
    tmp_path, qtbot, recorder, monkeypatch
) -> None:
    """The not-installed page offers the release-pinned URL, not the moving branch."""
    docs = _write_docs(tmp_path / "src", {"filters.md": "# Filters\n\nonly this guide is bundled.\n"})
    staged_root = tmp_path / "pkg"
    _stage(staged_root, docs)
    _use_bundle(monkeypatch, staged_root)

    window = help_reader.HelpReader(opener=recorder)
    qtbot.addWidget(window)
    assert not window.show_topic("research")  # research-quick-start.md is not in the bundle
    qtbot.wait(20)

    assert "not installed in this build" in window.browser.toPlainText()
    html = window.browser.toHtml()
    pinned = f"{_REPOSITORY}/blob/{REVISION}/docs/research-quick-start.md"
    assert pinned in html, "the missing-guide page must offer the release-pinned published URL"
    assert "blob/development" not in html, "the moving-branch URL must not be offered by a packaged build"


def test_open_online_uses_the_pinned_url_in_a_packaged_build(tmp_path, qtbot, recorder, monkeypatch) -> None:
    """The explicit online action leaves for the release the bundle was cut from."""
    docs = _write_docs(tmp_path / "src", {"filters.md": f"# Filters\n\n{MARKER}\n"})
    staged_root = tmp_path / "pkg"
    _stage(staged_root, docs)
    _use_bundle(monkeypatch, staged_root)

    window = help_reader.HelpReader(opener=recorder)
    qtbot.addWidget(window)
    assert window.show_topic("filters")
    qtbot.wait(20)
    window.open_online()

    assert recorder.opened == [f"{_REPOSITORY}/blob/{REVISION}/docs/filters.md"], recorder.opened


def test_the_sidebar_trusts_the_manifest_over_the_directory_listing(tmp_path, qtbot, recorder, monkeypatch) -> None:
    """A guide whose bytes no longer match the manifest is not installed."""
    docs = _write_docs(tmp_path / "src", {"filters.md": f"# Filters\n\n{MARKER}\n"})
    staged_root = tmp_path / "pkg"
    staged = _stage(staged_root, docs)
    tampered = staged / help_manifest.DOCS_SUBDIR / "filters.md"
    tampered.write_text(tampered.read_text(encoding="utf-8") + "\ntampered after staging\n", encoding="utf-8")
    _use_bundle(monkeypatch, staged_root)

    window = help_reader.HelpReader(opener=recorder)
    qtbot.addWidget(window)
    titles = [window.sidebar.topLevelItem(i).text(0) for i in range(window.sidebar.topLevelItemCount())]
    filters_item = window.sidebar.topLevelItem(titles.index("Filters"))
    assert not (filters_item.flags() & Qt.ItemFlag.ItemIsEnabled), "a hash-mismatched guide must show not installed"

    assert not window.show_topic("filters")
    qtbot.wait(20)
    assert "not installed in this build" in window.browser.toPlainText()


def test_a_rejected_guide_cannot_be_opened_through_another_guides_link(tmp_path, qtbot, recorder, monkeypatch) -> None:
    """Cross-document navigation applies the same bundle verdict as show_topic.

    Review thread on #1270: in a packaged bundle where a guide no longer matches
    its manifest, direct access rejects it but following another guide's link
    still rendered the rejected bytes. The link must show the same verdict.
    """
    docs = _write_docs(
        tmp_path / "src",
        {
            "research-quick-start.md": "# Research\n\nSee [Omaha](research-omaha.md).\n",
            "research-omaha.md": "# Omaha\n\nOMAHA-ORIGINAL-1224\n",
        },
    )
    staged_root = tmp_path / "pkg"
    staged = _stage(staged_root, docs)
    tampered = staged / help_manifest.DOCS_SUBDIR / "research-omaha.md"
    tampered.write_text(tampered.read_text(encoding="utf-8") + "\nOMAHA-TAMPERED-1224\n", encoding="utf-8")
    _use_bundle(monkeypatch, staged_root)

    window = help_reader.HelpReader(opener=recorder)
    qtbot.addWidget(window)
    assert not window.show_topic("research-omaha")  # direct access rejects it
    qtbot.wait(20)
    assert "not installed in this build" in window.browser.toPlainText()

    assert window.show_topic("research")  # the quick-start guide is carried
    qtbot.wait(20)
    window.follow_link(QUrl.fromLocalFile(str(tampered)))  # the Omaha link
    qtbot.wait(20)

    page = window.browser.toPlainText()
    assert "OMAHA-TAMPERED-1224" not in page, "a rejected guide must not render through another guide's link"
    assert "OMAHA-ORIGINAL-1224" not in page
    assert "not installed in this build" in page, "the link must show the same verdict as direct access"
