"""A staged diagram is readable in the actual Qt reader (#1131).

The build tool rewrites a Mermaid fence into an image reference beside the
staged page; these cases stage the synthetic fixture with a Qt-backed fake
renderer and open the result in the real ``HelpReader``, so the labels, the
image loading and the missing-resource diagnostic are checked where a player
would see them -- not in a browser.
"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

import pytest
from PySide6.QtGui import QImage

from fpdb_3_legacy import help_reader
from fpdb_3_legacy.help_diagrams import stage_diagrams

pytestmark = pytest.mark.qt

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "help_diagrams"
FINGERPRINT = "qt-test-fingerprint"

CLEAN_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="120" height="40" viewBox="0 0 120 40">'
    '<rect x="1" y="1" width="118" height="38" fill="#ffffff" stroke="#333333"/>'
    '<text x="10" y="24" font-size="14" fill="#333333">Diagramme ✅</text></svg>'
).encode()
FOREIGNOBJECT_SVG = (
    b'<svg xmlns="http://www.w3.org/2000/svg" width="120" height="40">'
    b'<foreignObject width="120" height="40"><div xmlns="http://www.w3.org/1999/xhtml">label</div></foreignObject></svg>'
)


def _png_bytes() -> bytes:
    image = QImage(64, 32, QImage.Format.Format_RGB32)
    image.fill(0xFF336699)
    with tempfile.TemporaryDirectory(prefix="help-diagrams-") as temp:
        path = Path(temp) / "fake.png"
        image.save(str(path))
        return path.read_bytes()


class QtRenderer:
    """A fake renderer that writes images Qt can really load."""

    def __init__(self, svg: bytes) -> None:
        self.svg = svg
        self.png = _png_bytes()

    def __call__(self, source: str, output: Path, image_format: str) -> None:
        output.write_bytes(self.svg if image_format == "svg" else self.png)


@pytest.fixture
def docs(tmp_path: Path) -> Path:
    target = tmp_path / "docs"
    shutil.copytree(FIXTURE, target, ignore=shutil.ignore_patterns("broken.md"))
    return target


def _stage(docs: Path, tmp_path: Path, svg: bytes):
    return stage_diagrams(
        docs,
        tmp_path / "staging",
        cache_dir=tmp_path / "cache",
        fingerprint=FINGERPRINT,
        render=QtRenderer(svg),
    )


def _open(reader: help_reader.HelpReader, staging: Path, qtbot) -> None:
    assert reader.show_document(staging / "guide.md", title="Staged guide")
    qtbot.wait(30)


def test_staged_svg_diagrams_are_served_by_the_reader(docs: Path, tmp_path: Path, qtbot) -> None:
    report = _stage(docs, tmp_path, CLEAN_SVG)
    assert {diagram.format for diagram in report.diagrams} == {"svg"}
    staging = tmp_path / "staging"

    window = help_reader.HelpReader(staging)
    qtbot.addWidget(window)
    _open(window, staging, qtbot)

    served = [url.toString() for url in window.browser.served_resources]
    assert len(served) == 3  # the two diagrams + the fixture's pixel.png
    assert sum(url.endswith(".svg") for url in served) == 2, served
    html = window.browser.toHtml()
    assert html.count("<img") >= 3

    # The rendered page carries ink, not a blank pane: labels and edges paint.
    window.show()
    window.browser.resize(900, 700)
    qtbot.wait(50)
    image = window.browser.grab().toImage()
    ink = sum(
        1
        for y in range(0, image.height(), 5)
        for x in range(0, image.width(), 5)
        if image.pixelColor(x, y).name() != "#ffffff"
    )
    assert ink > 50, "the staged diagrams rendered as a blank page"


def test_a_browser_only_svg_falls_back_to_a_png_the_reader_loads(docs: Path, tmp_path: Path, qtbot) -> None:
    report = _stage(docs, tmp_path, FOREIGNOBJECT_SVG)
    assert {diagram.format for diagram in report.diagrams} == {"png"}
    staging = tmp_path / "staging"

    window = help_reader.HelpReader(staging)
    qtbot.addWidget(window)
    _open(window, staging, qtbot)

    served = [url.toString() for url in window.browser.served_resources]
    assert sum(url.endswith(".png") for url in served) == 3  # two diagrams + pixel.png
    assert not any(url.endswith(".svg") for url in served)


def test_a_missing_staged_image_is_requested_but_not_served(docs: Path, tmp_path: Path, qtbot) -> None:
    report = _stage(docs, tmp_path, CLEAN_SVG)
    staging = tmp_path / "staging"
    (staging / report.diagrams[0].image).unlink()

    window = help_reader.HelpReader(staging)
    qtbot.addWidget(window)
    _open(window, staging, qtbot)

    requested = [url.toString() for url in window.browser.requested_resources]
    served = [url.toString() for url in window.browser.served_resources]
    assert any(url.endswith(report.diagrams[0].image) for url in requested)
    assert not any(url.endswith(report.diagrams[0].image) for url in served)
    assert len(served) == 2  # the other diagram and pixel.png still load


def test_the_reader_still_refuses_resources_outside_the_staging_tree(docs: Path, tmp_path: Path, qtbot) -> None:
    _stage(docs, tmp_path, CLEAN_SVG)
    staging = tmp_path / "staging"
    outside = tmp_path / "outside.png"
    QImage(8, 8, QImage.Format.Format_RGB32).save(str(outside))
    (staging / "guide.md").write_text(
        (staging / "guide.md").read_text(encoding="utf-8") + "\n![secret](../outside.png)\n", encoding="utf-8"
    )

    window = help_reader.HelpReader(staging)
    qtbot.addWidget(window)
    _open(window, staging, qtbot)

    served = [url.toString() for url in window.browser.served_resources]
    assert not any(url.endswith("outside.png") for url in served)
