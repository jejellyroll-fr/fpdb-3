"""Offline HTML replay assembly: escaping, navigation, size rules (#1120).

These tests pin the pure half of :mod:`fpdb_3_legacy.replay_html` -- no
QApplication needed: every interpolated field is escaped, the document loads
no remote resource and carries no script, navigation is anchor links that any
engine focuses from the keyboard, images ride as base64 data URIs, the size
ceiling names its alternatives, and the save is atomic.
"""

from __future__ import annotations

import base64
import re
from pathlib import Path

import pytest

from fpdb_3_legacy.replay_html import (
    HtmlDocument,
    HtmlOptions,
    HtmlPage,
    HtmlRefused,
    _size_reasons,
    assemble_html,
)

# A real 1x1 PNG, so the data-URI round-trip test decodes genuine bytes.
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVRIMWNgYGD4z8AABz0B8fNF2t8AAAAASUVORK5CYII="
)


def page(anchor: str, street: str, title: str, caption: str, png: bytes = PNG) -> HtmlPage:
    return HtmlPage(anchor=anchor, street=street, street_title=title, caption=caption, png=png)


def test_every_interpolated_field_is_escaped() -> None:
    nasty = '<script>alert("x")</script>&<img src=x onerror=alert(1)>'
    document = assemble_html([page("f0", "FLOP", nasty, nasty)], title=nasty)
    assert "<script>" not in document
    assert "<img src=x" not in document
    assert "&lt;script&gt;" in document  # the payload survives only as inert text
    assert "&amp;" in document


def test_the_document_loads_no_remote_resource_and_no_script() -> None:
    document = assemble_html([page("f0", "FLOP", "Flop", "see https://evil.example/x.png")], title="t")
    lowered = document.lower()
    assert "<script" not in lowered
    assert "<link" not in lowered
    assert "@import" not in lowered
    assert "url(" not in lowered
    assert 'src="http' not in lowered
    assert 'href="http' not in lowered
    # a URL inside a caption is inert text, never a loaded resource
    assert "https://evil.example/x.png" in document
    assert 'href="https://evil.example' not in document
    assert 'src="https://evil.example' not in document


def test_navigation_is_anchor_links_without_javascript() -> None:
    pages = [
        page("f0", "PREFLOP", "Preflop", "c0"),
        page("f1", "PREFLOP", "Preflop", "c1"),
        page("f2", "FLOP", "Flop", "c2"),
    ]
    document = assemble_html(pages, title="t")
    assert 'id="f0"' in document and 'href="#f1"' in document and 'href="#f2"' in document
    first = document.split('id="f0"')[1].split("</article>")[0]
    assert 'rel="prev"' not in first  # the first page has no previous link
    assert 'rel="next"' in first
    last = document.split('id="f2"')[1].split("</article>")[0]
    assert 'rel="next"' not in last  # the last page has no next link
    assert 'rel="prev"' in last
    streets = document.split('aria-label="Streets"')[1].split("</nav>")[0]
    assert 'href="#f0"' in streets and 'href="#f2"' in streets
    assert 'href="#f1"' not in streets  # one link per street, to its first page


def test_the_document_declares_language_viewport_and_focusable_links() -> None:
    document = assemble_html([page("f0", "FLOP", "Flop", "c")])
    assert '<html lang="en">' in document
    assert 'name="viewport"' in document  # mobile layout
    assert "<a href=" in document  # natively focusable and activatable from the keyboard


def test_unbroken_custom_title_can_wrap_on_mobile() -> None:
    title = "SyntheticTitle" * 20
    document = assemble_html([page("f0", "FLOP", "Flop", "caption")], title=title)
    assert f"<h1>{title}</h1>" in document
    style = re.search(r"<style>(.*?)</style>", document, re.DOTALL)
    assert style is not None
    heading_rules = re.findall(r"(?:^|})\s*h1\s*\{([^}]*)\}", style.group(1), re.MULTILINE)
    assert any(re.search(r"(?:^|;)\s*overflow-wrap\s*:\s*anywhere\s*(?:;|$)", rule) for rule in heading_rules)


def test_decisions_are_grouped_in_responsive_street_columns() -> None:
    pages = [
        page("f0", "PREFLOP", "Preflop", "Open $1"),
        page("f1", "PREFLOP", "Preflop", "Call $1"),
        page("f2", "FLOP", "Flop", "Bet $2"),
        page("f3", "TURN", "Turn", "Check"),
        page("f4", "RIVER", "River", "Showdown"),
    ]
    document = assemble_html(pages, title="Compact replay")

    assert document.count('class="street"') == 4
    assert document.count('class="decision"') == 5
    assert document.count('class="decisions"') == 4
    assert 'grid-template-columns: repeat(4, minmax(0, 1fr))' in document
    assert 'grid-template-columns: repeat(2, minmax(0, 1fr))' in document
    assert 'grid-template-columns: minmax(0, 1fr)' in document
    assert 'article.decision img { display: block; max-width: 100%; height: auto;' in document
    assert 'nav.pages { display: flex; gap: .75rem;' in document
    assert 'aria-labelledby="street-0"' in document
    assert '<h3>Decision 1/5</h3>' in document and 'id="f1"' in document


def test_images_ride_as_base64_data_uris() -> None:
    document = assemble_html([page("f0", "FLOP", "Flop", "c")])
    payload = re.search(r"data:image/png;base64,([A-Za-z0-9+/=]+)", document)
    assert payload is not None
    assert base64.b64decode(payload.group(1)) == PNG


def test_html_options_validate_their_inputs() -> None:
    with pytest.raises(ValueError):
        HtmlOptions(logical_width=0)
    with pytest.raises(ValueError):
        HtmlOptions(logical_height=-1)
    with pytest.raises(ValueError):
        HtmlOptions(max_bytes=0)
    with pytest.raises(ValueError):
        HtmlOptions(dpr=0.0)
    with pytest.raises(ValueError):
        HtmlOptions(dpr=5.0)
    with pytest.raises(ValueError):
        HtmlOptions(hero_cards="yes")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        HtmlOptions(title=42)  # type: ignore[arg-type]
    HtmlOptions()  # the defaults are valid


def test_the_size_rule_names_the_measured_size_and_the_alternatives() -> None:
    reasons = _size_reasons(10_000, 3, 5_000, estimated=False)
    assert len(reasons) == 1
    assert "10000" in reasons[0] and "5000" in reasons[0] and "3 frames" in reasons[0]
    assert "smaller resolution" in reasons[0] and "single PNG" in reasons[0]
    early = _size_reasons(10_000, 3, 5_000, estimated=True)
    assert "at least" in early[0]  # the early warning is a lower bound


def test_the_document_is_well_formed() -> None:
    """Tag balance: a browser must parse the document without error recovery."""

    from html.parser import HTMLParser

    class Balance(HTMLParser):
        VOID = frozenset({"meta", "img", "br", "hr", "input", "link"})

        def __init__(self) -> None:
            super().__init__()
            self.stack: list[str] = []
            self.errors: list[str] = []

        def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
            if tag not in self.VOID:
                self.stack.append(tag)

        def handle_endtag(self, tag: str) -> None:
            if not self.stack or self.stack[-1] != tag:
                self.errors.append(tag)
            else:
                self.stack.pop()

    document = assemble_html(
        [page("f0", "PREFLOP", "Preflop", "c0"), page("f1", "FLOP", "Flop", "c1")],
        title="t <b>",
    )
    parser = Balance()
    parser.feed(document)
    parser.close()
    assert not parser.errors
    assert not parser.stack


def test_save_to_wraps_tempfile_creation_failures(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An unwritable directory or full filesystem fails inside mkstemp: HtmlRefused, never a raw OSError."""
    document = HtmlDocument(
        html="<!DOCTYPE html>\n<html></html>\n",
        filename="replay.html",
        page_count=1,
        byte_count=30,
        image_bytes=4,
        elapsed_ms=1.0,
    )

    def fail_mkstemp(*args: object, **kwargs: object) -> object:
        raise OSError("disk full")

    monkeypatch.setattr("fpdb_3_legacy.replay_html.tempfile.mkstemp", fail_mkstemp)
    with pytest.raises(HtmlRefused, match="disk full"):
        document.save_to(tmp_path / "replay.html")
    assert not list(tmp_path.glob("*.part"))  # no temporary file was ever created


def test_save_to_writes_atomically_and_reports_failures(tmp_path: Path) -> None:
    document = HtmlDocument(
        html="<!DOCTYPE html>\n<html></html>\n",
        filename="replay.html",
        page_count=1,
        byte_count=30,
        image_bytes=4,
        elapsed_ms=1.0,
    )
    target = document.save_to(tmp_path / "replay.html")
    assert target.read_text(encoding="utf-8") == document.html
    assert not list(tmp_path.glob("*.part"))
    with pytest.raises(HtmlRefused):
        document.save_to(tmp_path / "missing" / "replay.html")  # no such directory
    with pytest.raises(HtmlRefused):
        document.save_to(tmp_path / "replay.html", cancel=lambda: True)
    with pytest.raises(HtmlRefused):
        document.save_to(tmp_path)  # a directory cannot be replaced by a file
    assert not list(tmp_path.glob("*.part"))  # no partial file is ever left behind
    assert (tmp_path / "replay.html").read_text(encoding="utf-8") == document.html
