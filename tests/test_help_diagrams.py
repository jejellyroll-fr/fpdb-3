"""Build-time Mermaid rendering for the offline help guides (#1131).

The renderer is a fake: ordinary Python jobs never set up Node or a browser.
The synthetic fixture carries multiple diagrams, Unicode labels, an ordinary
code fence whose content mentions mermaid, a tilde fence, and a broken diagram.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from fpdb_3_legacy.help_diagrams import (
    DiagramsError,
    cache_key,
    check_staging,
    describe_diagram,
    find_fences,
    is_qt_compatible_svg,
    stage_diagrams,
)
from fpdb_3_legacy.help_manifest import build_manifest
from fpdb_3_legacy.help_topics import HelpTopic

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "help_diagrams"
FINGERPRINT = "test-toolchain-fingerprint"

CLEAN_SVG = b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><text>ok</text></svg>'
FOREIGNOBJECT_SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><foreignObject><div>label</div></foreignObject></svg>'
PNG_BYTES = b"\x89PNG\r\n\x1a\nfake-png"


class FakeRenderer:
    """Records calls and writes canned bytes; fails on demand."""

    def __init__(self, svg: bytes = CLEAN_SVG, fail_on: str | None = None) -> None:
        self.svg = svg
        self.fail_on = fail_on
        self.calls: list[tuple[str, str]] = []

    def __call__(self, source: str, output: Path, image_format: str) -> None:
        self.calls.append((source, image_format))
        if self.fail_on and self.fail_on in source:
            raise RuntimeError("Parse error on line 3")
        output.write_bytes(self.svg if image_format == "svg" else PNG_BYTES)


@pytest.fixture
def docs(tmp_path: Path) -> Path:
    """A writable copy of the synthetic fixture, as the authoring docs.

    ``broken.md`` stays out: only the error-reporting test adds it, so the
    other tests count exactly the two diagrams of ``guide.md``.
    """
    target = tmp_path / "docs"
    shutil.copytree(FIXTURE, target, ignore=shutil.ignore_patterns("broken.md"))
    return target


def stage(docs: Path, tmp_path: Path, renderer: FakeRenderer, fingerprint: str = FINGERPRINT):
    return stage_diagrams(
        docs,
        tmp_path / "staging",
        cache_dir=tmp_path / "cache",
        fingerprint=fingerprint,
        render=renderer,
    )


# -- fence discovery -----------------------------------------------------


def test_find_fences_reads_multiple_diagrams_with_unicode(docs: Path) -> None:
    fences = find_fences((docs / "guide.md").read_text(encoding="utf-8"), Path("guide.md"))

    assert len(fences) == 2
    flowchart, sequence = fences
    assert flowchart.index == 0 and sequence.index == 1
    assert "dépôt 📥" in flowchart.source
    assert flowchart.source.startswith("flowchart LR")
    assert sequence.source.startswith("sequenceDiagram")
    assert (flowchart.first_line, flowchart.last_line) == (7, 12)
    assert (sequence.first_line, sequence.last_line) == (26, 32)


def test_a_mermaid_line_inside_an_ordinary_fence_is_content(docs: Path) -> None:
    text = (docs / "guide.md").read_text(encoding="utf-8")
    fences = find_fences(text, Path("guide.md"))
    # The ```mermaid line inside the four-backtick python fence is content.
    assert all("this line is fence content" not in fence.source for fence in fences)
    assert all("print(" not in fence.source for fence in fences)


def test_pages_without_fences_are_ignored(docs: Path) -> None:
    assert not find_fences((docs / "other.md").read_text(encoding="utf-8"), Path("other.md"))


def test_an_unterminated_fence_is_not_a_diagram() -> None:
    assert not find_fences("```mermaid\ngraph TD\n", Path("x.md"))


# -- alternative text ------------------------------------------------------


def test_alt_text_is_descriptive_and_single_line(docs: Path) -> None:
    fence = find_fences((docs / "guide.md").read_text(encoding="utf-8"), Path("guide.md"))[0]
    alt = describe_diagram(fence)
    assert "flowchart" in alt
    assert "guide.md" in alt
    assert "Start — dépôt 📥" in alt  # the first quoted label
    assert "\n" not in alt


# -- SVG validation ---------------------------------------------------------


def test_qt_compatible_svg_accepts_plain_svg() -> None:
    assert is_qt_compatible_svg(CLEAN_SVG)
    # The SVG namespace is not an external reference.
    assert is_qt_compatible_svg(
        b'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"></svg>'
    )


@pytest.mark.parametrize(
    "svg",
    [
        FOREIGNOBJECT_SVG,
        b"<svg><script>alert(1)</script></svg>",
        b'<svg><a href="https://evil.example/x">x</a></svg>',
        b'<svg><image href="//evil.example/x.png"/></svg>',
        b'<svg><a href="javascript:alert(1)">x</a></svg>',
        b"not an svg at all",
        b"\xff\xfe invalid utf-8",
    ],
)
def test_qt_compatible_svg_rejects_browser_only_features(svg: bytes) -> None:
    assert not is_qt_compatible_svg(svg)


# -- staging ----------------------------------------------------------------


def test_staging_rewrites_only_the_staging_tree(docs: Path, tmp_path: Path) -> None:
    before = {path.relative_to(docs): path.read_bytes() for path in docs.rglob("*") if path.is_file()}
    renderer = FakeRenderer()
    report = stage(docs, tmp_path, renderer)

    # The authoring sources are byte-identical afterwards.
    after = {path.relative_to(docs): path.read_bytes() for path in docs.rglob("*") if path.is_file()}
    assert after == before

    staging = tmp_path / "staging"
    staged_guide = (staging / "guide.md").read_text(encoding="utf-8")
    # Both diagram sources are gone, replaced by image references...
    assert "B{Valide ?}" not in staged_guide
    assert "participant A as Lecteur Qt" not in staged_guide
    assert staged_guide.count("![") == 4  # two diagrams + the picture + the inline-code sample
    # ...while the ordinary python fence -- including its ```mermaid content
    # line --, the surrounding links and the inline code survive byte for byte.
    assert "[the other page](other.md)" in staged_guide
    assert "![a picture](pixel.png)" in staged_guide
    assert "````python" in staged_guide
    assert "```mermaid\nthis line is fence content, not a diagram\n```" in staged_guide
    assert "`![not an image](nope.png)`" in staged_guide
    assert "[a link](other.md#section)" in staged_guide
    # Untouched pages are copied as they are.
    assert (staging / "other.md").read_bytes() == (docs / "other.md").read_bytes()
    assert report.rewritten_files == 1
    assert len(report.diagrams) == 2
    assert report.rendered == 2 and report.cache_hits == 0


def test_staged_images_sit_beside_the_page_with_alt_text(docs: Path, tmp_path: Path) -> None:
    report = stage(docs, tmp_path, FakeRenderer())
    staging = tmp_path / "staging"
    staged_guide = (staging / "guide.md").read_text(encoding="utf-8")
    for diagram in report.diagrams:
        assert (staging / diagram.image).is_file()
        assert f"![{diagram.alt}]({diagram.image})" in staged_guide
        assert diagram.format == "svg"
        assert diagram.image.endswith(".svg")


def test_markdown_in_a_label_cannot_hijack_the_image_reference(docs: Path, tmp_path: Path) -> None:
    """A quoted label carrying link syntax must not steer the manifest walk.

    The reference extractors match the alt text of ``![alt](target)`` with a
    character class that stops at the first ``]`` and do not honour backslash
    escapes, so the description embedded in the reference must carry no
    Markdown metacharacters at all.
    """
    (docs / "guide.md").write_text(
        '# Synthetic guide\n\n```mermaid\nflowchart LR\n    A["Read [the guide](other.md)"] --> B["Done"]\n```\n',
        encoding="utf-8",
    )
    report = stage(docs, tmp_path, FakeRenderer())
    staging = tmp_path / "staging"
    staged_guide = (staging / "guide.md").read_text(encoding="utf-8")
    diagram = report.diagrams[0]
    # The description survives, neutralized: no bracket left to close the alt early.
    assert "Read (the guide)(other.md)" in diagram.alt
    assert "]" not in diagram.alt and "[" not in diagram.alt
    assert f"![{diagram.alt}]({diagram.image})" in staged_guide
    # The real manifest walk over the staged tree discovers the rendered image...
    topic = HelpTopic(id="synthetic", title="Synthetic", filename="guide.md")
    paths = {entry.path for entry in build_manifest(staging, [topic]).entries}
    assert diagram.image in paths
    # ...and never follows the link written inside the label (other.md is
    # otherwise unreferenced in this tree).
    assert "other.md" not in paths


def test_browser_only_svg_falls_back_to_png(docs: Path, tmp_path: Path) -> None:
    report = stage(docs, tmp_path, FakeRenderer(svg=FOREIGNOBJECT_SVG))
    assert {diagram.format for diagram in report.diagrams} == {"png"}
    staging = tmp_path / "staging"
    for diagram in report.diagrams:
        assert diagram.image.endswith(".png")
        assert (staging / diagram.image).read_bytes() == PNG_BYTES


def test_cache_reuses_unchanged_diagrams(docs: Path, tmp_path: Path) -> None:
    renderer = FakeRenderer()
    first = stage(docs, tmp_path, renderer)
    assert first.rendered == 2
    calls_after_first = len(renderer.calls)

    second = stage(docs, tmp_path, renderer)
    assert second.rendered == 0 and second.cache_hits == 2
    assert len(renderer.calls) == calls_after_first  # nothing re-rendered


def test_only_the_changed_diagram_is_re_rendered(docs: Path, tmp_path: Path) -> None:
    renderer = FakeRenderer()
    stage(docs, tmp_path, renderer)
    calls_after_first = len(renderer.calls)

    guide = docs / "guide.md"
    guide.write_text(guide.read_text(encoding="utf-8").replace("Rendu", "Rendu v2"), encoding="utf-8")
    second = stage(docs, tmp_path, renderer)

    assert second.rendered == 1 and second.cache_hits == 1
    assert len(renderer.calls) == calls_after_first + 1
    changed = [diagram for diagram in second.diagrams if not diagram.cache_hit]
    assert "Rendu v2" in changed[0].fence.source


def test_a_new_toolchain_fingerprint_invalidates_the_cache(docs: Path, tmp_path: Path) -> None:
    renderer = FakeRenderer()
    stage(docs, tmp_path, renderer)
    calls_after_first = len(renderer.calls)

    second = stage(docs, tmp_path, renderer, fingerprint="other-toolchain")
    assert second.rendered == 2 and second.cache_hits == 0
    assert len(renderer.calls) == calls_after_first + 2
    assert cache_key("diagram", "a") != cache_key("diagram", "b")
    assert cache_key("diagram", "a") != cache_key("other", "a")


def test_a_failed_diagram_reports_its_source_and_source_text(docs: Path, tmp_path: Path) -> None:
    shutil.copy2(FIXTURE / "broken.md", docs / "broken.md")
    renderer = FakeRenderer(fail_on="INVALID DIAGRAM SOURCE")
    with pytest.raises(DiagramsError) as refused:
        stage(docs, tmp_path, renderer)
    assert refused.value.source.name == "broken.md"
    assert "INVALID DIAGRAM SOURCE" in refused.value.diagram
    assert "broken.md" in str(refused.value)
    assert "Parse error" in str(refused.value)


def test_staging_directory_guards(docs: Path, tmp_path: Path) -> None:
    with pytest.raises(DiagramsError):
        stage_diagrams(docs, docs, cache_dir=tmp_path / "cache", fingerprint=FINGERPRINT, render=FakeRenderer())
    with pytest.raises(DiagramsError):
        stage_diagrams(
            docs, docs / "nested", cache_dir=tmp_path / "cache", fingerprint=FINGERPRINT, render=FakeRenderer()
        )
    with pytest.raises(DiagramsError):
        stage_diagrams(
            docs / ".." / "docs", tmp_path, cache_dir=tmp_path / "cache", fingerprint=FINGERPRINT, render=FakeRenderer()
        )


def test_cache_inside_the_docs_tree_is_refused(docs: Path, tmp_path: Path) -> None:
    """A cache in the authoring tree would write generated images into it."""
    before = {path.relative_to(docs): path.read_bytes() for path in docs.rglob("*") if path.is_file()}
    for cache_dir in (docs, docs / "cache", docs / "nested" / "deep"):
        with pytest.raises(DiagramsError) as refused:
            stage_diagrams(
                docs, tmp_path / "staging", cache_dir=cache_dir, fingerprint=FINGERPRINT, render=FakeRenderer()
            )
        assert "cache" in str(refused.value)
    # Nothing was rendered into the authoring tree and no cache directory
    # appeared there, so later runs cannot copy generated entries into staging.
    after = {path.relative_to(docs): path.read_bytes() for path in docs.rglob("*") if path.is_file()}
    assert after == before
    assert not (docs / "cache").exists()
    assert not (docs / "nested").exists()


# -- release check ------------------------------------------------------------


def test_check_staging_accepts_a_fresh_tree(docs: Path, tmp_path: Path) -> None:
    stage(docs, tmp_path, FakeRenderer())
    assert not check_staging(docs, tmp_path / "staging", cache_dir=tmp_path / "cache", fingerprint=FINGERPRINT)


def test_check_staging_reports_missing_and_stale_outputs(docs: Path, tmp_path: Path) -> None:
    report = stage(docs, tmp_path, FakeRenderer())
    staging = tmp_path / "staging"

    # A deleted staged image is reported.
    (staging / report.diagrams[0].image).unlink()
    problems = check_staging(docs, staging, cache_dir=tmp_path / "cache", fingerprint=FINGERPRINT)
    assert any("missing" in problem for problem in problems)

    # A different toolchain fingerprint makes every output stale.
    problems = check_staging(docs, staging, cache_dir=tmp_path / "cache", fingerprint="other-toolchain")
    assert problems and all("toolchain" in problem or "stale" in problem for problem in problems)

    # No staging tree at all.
    shutil.rmtree(staging)
    problems = check_staging(docs, staging, cache_dir=tmp_path / "cache", fingerprint=FINGERPRINT)
    assert any("no staged page" in problem for problem in problems)


def test_check_staging_ignores_pages_without_fences(docs: Path, tmp_path: Path) -> None:
    stage(docs, tmp_path, FakeRenderer())
    (docs / "other.md").write_text("# changed\n", encoding="utf-8")
    assert not check_staging(docs, tmp_path / "staging", cache_dir=tmp_path / "cache", fingerprint=FINGERPRINT)


# -- the real toolchain, opt-in ------------------------------------------------


@pytest.mark.skipif(
    not __import__("os").environ.get("FPDB_MERMAID_INTEGRATION"),
    reason="set FPDB_MERMAID_INTEGRATION=1 to render with the real pinned Mermaid CLI (network)",
)
def test_the_pinned_toolchain_renders_the_fixture(docs: Path, tmp_path: Path) -> None:
    """End to end with the real pinned CLI; opt-in because it downloads npm packages."""
    from fpdb_3_legacy.help_diagrams import MermaidToolchain, MmdcRenderer

    root = Path(__file__).resolve().parents[1]
    toolchain = MermaidToolchain(tmp_path / "toolchain", manifest_dir=root / "tools" / "mermaid")
    report = stage_diagrams(
        docs,
        tmp_path / "staging",
        cache_dir=tmp_path / "cache",
        fingerprint=toolchain.fingerprint(),
        render=MmdcRenderer(toolchain),
    )
    assert len(report.diagrams) == 2
    for diagram in report.diagrams:
        image = tmp_path / "staging" / diagram.image
        assert image.is_file() and image.stat().st_size > 100
        if diagram.format == "svg":
            assert is_qt_compatible_svg(image.read_bytes())
