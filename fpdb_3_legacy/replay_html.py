"""Self-contained offline HTML replay of the decision prefix (#1120).

Packages the Python-rendered anonymous spot images (#1117) and the allowlisted
action captions (#1111/#1113) of every decision frame up to a selected decision
into ONE HTML file that opens locally with the network and scripting disabled:

* **no JavaScript at all** -- navigation is plain anchor links (previous/next
  per frame, one link per street), which every browser engine focuses and
  activates from the keyboard natively; any future playback script stays
  optional and limited to controls, per the issue;
* **no remote anything** -- no remote fonts (system font stack only), no
  trackers, no <link>, no @import, no url() references; images ride along as
  base64 data URIs;
* **no raw histories and no hidden future frames** -- every caption is the
  #1111 allowlisted view of that frame's #1113 prefix (the same text the forum
  copy renders), every image is the #1117 anonymous render of the same cutoff,
  and nothing past the selected decision is embedded anywhere in the file;
* **untrusted fields are escaped** -- every interpolated string goes through
  ``html.escape(..., quote=True)``; the only raw bytes in the document are the
  base64 image payloads, whose alphabet cannot break out of the attribute;
* **fail-closed** -- unsupported visibility rules refuse through the #1113/
  #1111/#1117 layers unchanged, and an export that would exceed
  :attr:`HtmlOptions.max_bytes` is refused with the measured size and the
  smaller-resolution / single-PNG alternatives, before any file is written.

Rendering constraint (inherited from #1115): the frame renders swap
process-wide state (the gettext builtin and the format locale), so
:func:`render_spot_html` must run on the GUI thread and never concurrently
with other rendering -- the #1117 render lock serializes the individual
frames, and this module renders them one after another, in order.

The pure assembly (:func:`assemble_html`) needs no Qt, so the escaping,
navigation and size-rule tests run without a QApplication; only
:func:`render_spot_html` renders.
"""

from __future__ import annotations

import base64
import html
import os
import tempfile
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from fpdb_3_legacy.replay_context import ReplayContexts
from fpdb_3_legacy.replay_prefix import DecisionCutoff, decision_cutoff, prefix_view
from fpdb_3_legacy.replay_share import (
    _STREET_TITLES,  # private import; precedent: replay_png and the share dialog import it too
    ExportOptions,
    PublicHandView,
    render_export,
    suggested_filename,
)

#: The document's vocabulary is fixed: no script, no remote reference can appear.
_STYLE: Final = """\
:root { color-scheme: light dark; }
body { --ink: #17241f; --muted: #52645c; --surface: #f1f5f2; --line: #c8d4cd; --accent: #176b4a; color: var(--ink); font-family: system-ui, -apple-system, "Segoe UI", sans-serif; margin: 1rem auto; max-width: 88rem; padding: 0 1rem; line-height: 1.45; }
h1 { overflow-wrap: anywhere; }
@media (prefers-color-scheme: dark) { body { --ink: #edf5f0; --muted: #a9beb1; --surface: #1b2821; --line: #3c5044; --accent: #72d5a5; } }
nav.streets { display: flex; gap: .5rem; overflow-x: auto; padding: .5rem 0 1rem; }
nav.streets a { color: var(--accent); font-weight: 700; padding: .35rem .7rem; border: 1px solid var(--line); border-radius: .5rem; white-space: nowrap; }
main.timeline { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: .75rem; align-items: start; }
section.street { min-width: 0; }
section.street h2 { margin: 0; padding: .55rem .7rem; background: var(--surface); border: 1px solid var(--line); border-radius: .5rem; font-size: 1rem; }
article.decision { min-width: 0; margin-top: .6rem; padding: .65rem; border: 1px solid var(--line); border-radius: .55rem; background: var(--surface); }
article.decision h3 { margin: 0 0 .4rem; font-size: .85rem; color: var(--muted); }
article.decision img { display: block; max-width: 100%; height: auto; border-radius: .3rem; }
pre.caption { white-space: pre-wrap; overflow-wrap: anywhere; margin: .55rem 0; font-family: ui-monospace, SFMono-Regular, monospace; font-size: .76rem; }
nav.pages { display: flex; gap: .75rem; font-size: .8rem; }
nav.pages a { color: var(--accent); }
@media (max-width: 68rem) { main.timeline { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
@media (max-width: 42rem) { body { margin: .5rem auto; padding: 0 .6rem; } main.timeline { grid-template-columns: minmax(0, 1fr); } }
"""


def _esc(value: Any) -> str:
    """Escape one interpolated field; nothing untrusted reaches the markup raw."""
    return html.escape(str(value), quote=True)


class HtmlRefused(Exception):
    """The HTML export refuses, fail-closed, with every reason."""

    def __init__(self, reasons: list[str]) -> None:
        super().__init__("; ".join(reasons))
        self.reasons: tuple[str, ...] = tuple(reasons)


@dataclass(frozen=True)
class HtmlOptions:
    """The explicit inputs of one offline HTML export.

    Everything the document depends on is a value here: the render resolution
    (smaller means smaller files), the hero-card visibility (mirrored into the
    #1111 export options), the size ceiling and the optional document title.
    """

    logical_width: int = 480
    logical_height: int = 300
    dpr: float = 1.0
    hero_cards: bool = True
    max_bytes: int = 8_000_000
    title: str = ""

    def __post_init__(self) -> None:
        for name, value in (
            ("logical_width", self.logical_width),
            ("logical_height", self.logical_height),
            ("max_bytes", self.max_bytes),
        ):
            if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
                msg = f"{name} must be a positive int, not {value!r}"
                raise ValueError(msg)
        if not isinstance(self.dpr, (int, float)) or isinstance(self.dpr, bool) or not 0 < self.dpr <= 4:
            msg = f"dpr must be a number in (0, 4], not {self.dpr!r}"
            raise ValueError(msg)
        if not isinstance(self.hero_cards, bool):
            msg = f"hero_cards must be a bool, not {self.hero_cards!r}"
            raise ValueError(msg)
        if not isinstance(self.title, str):
            msg = f"title must be a str, not {self.title!r}"
            raise ValueError(msg)


@dataclass(frozen=True)
class HtmlPage:
    """One assembled frame page: its anchor, street, caption and PNG bytes.

    ``caption`` is the allowlisted plain text of the frame's prefix view,
    unescaped -- :func:`assemble_html` escapes it, so a caller cannot inject
    markup through it. ``png`` is the #1117 encoding of the anonymous render.
    """

    anchor: str
    street: str
    street_title: str
    caption: str
    png: bytes


@dataclass(frozen=True)
class HtmlDocument:
    """The finished single-file export and its public metrics.

    ``byte_count`` is the file size; ``image_bytes`` is the decoded image
    memory the export held, summed from the #1117 renders' own
    ``memory_bytes`` (``QImage.sizeInBytes``) -- the stack's memory metric.
    """

    html: str
    filename: str
    page_count: int
    byte_count: int
    image_bytes: int
    elapsed_ms: float

    def save_to(self, path: str | Path, cancel: Callable[[], bool] | None = None) -> Path:
        """Write the document to an explicit file *path*, atomically.

        The bytes go to a temporary file in the same directory and are moved
        into place with ``os.replace``, so a reader never sees a partial file.
        Any write failure -- including the temporary file's creation on an
        unwritable directory or a full filesystem -- is reported as
        :class:`HtmlRefused`, and cancellation leaves no partial file.
        """
        target = Path(path)
        if not target.parent.is_dir():
            raise HtmlRefused([f"the target directory {target.parent} does not exist"])
        if cancel is not None and cancel():
            raise HtmlRefused(["the export was cancelled before the file was written"])
        data = self.html.encode("utf-8")
        try:
            handle, temporary = tempfile.mkstemp(dir=target.parent, prefix=target.name + ".", suffix=".part")
        except OSError as exc:
            # An unwritable directory or a full filesystem fails here, before
            # any temporary file exists -- nothing to clean up.
            raise HtmlRefused([f"could not write {target}: {exc}"]) from exc
        try:
            with os.fdopen(handle, "wb") as stream:
                stream.write(data)
            os.replace(temporary, target)
        except OSError as exc:
            Path(temporary).unlink(missing_ok=True)  # best-effort: no partial file is left behind
            raise HtmlRefused([f"could not write {target}: {exc}"]) from exc
        return target


def _size_reasons(byte_count: int, page_count: int, max_bytes: int, *, estimated: bool) -> list[str]:
    """The refusal reasons when an export would exceed the size ceiling.

    ``estimated`` marks the early warning (a lower bound computed from the
    first rendered frame, before every frame is rendered); the message names
    the size and the two alternatives the issue asks to offer: a smaller
    resolution or a single PNG (#1117).
    """
    kind = "at least about " if estimated else ""
    return [
        f"the export would be {kind}{byte_count} bytes across {page_count} frames, "
        f"over the {max_bytes} byte ceiling: choose a smaller resolution "
        f"(logical_width/logical_height/dpr) or export a single PNG instead"
    ]


def assemble_html(pages: Sequence[HtmlPage], *, title: str = "") -> str:
    """Assemble the single-file document from assembled pages. Pure, no Qt.

    Every interpolated field is escaped with ``html.escape(..., quote=True)``;
    the document carries no script, no remote reference and no remote font --
    navigation is anchor links only, so it works with scripting disabled and
    from the keyboard in any engine.
    """
    heading = _esc(title) if title else "Replay"
    streets: list[tuple[str, str, str]] = []  # (street, title, first anchor), in order
    for page in pages:
        if not streets or streets[-1][0] != page.street:
            streets.append((page.street, page.street_title, page.anchor))
    street_nav = "".join(f'<a href="#{_esc(anchor)}">{_esc(street_title)}</a>' for _s, street_title, anchor in streets)
    total = len(pages)
    sections = []
    street_groups: list[list[tuple[int, HtmlPage]]] = []
    for index, page in enumerate(pages):
        if not street_groups or street_groups[-1][-1][1].street != page.street:
            street_groups.append([])
        street_groups[-1].append((index, page))

    for group_index, group in enumerate(street_groups):
        _first_index, first_page = group[0]
        decisions = []
        for index, page in group:
            previous = (
                f'<a href="#{_esc(pages[index - 1].anchor)}" rel="prev">Previous</a>'
                if index > 0
                else "<span>Previous</span>"
            )
            following = (
                f'<a href="#{_esc(pages[index + 1].anchor)}" rel="next">Next</a>'
                if index + 1 < total
                else "<span>Next</span>"
            )
            payload = base64.b64encode(page.png).decode("ascii")
            alt = _esc(f"{page.street_title}, decision {index + 1} of {total}")
            decisions.append(
                f'<article class="decision" id="{_esc(page.anchor)}">\n'
                f"<h3>Decision {index + 1}/{total}</h3>\n"
                f'<img src="data:image/png;base64,{payload}" alt="{alt}">\n'
                f'<pre class="caption">{_esc(page.caption)}</pre>\n'
                f'<nav class="pages" aria-label="Decision {index + 1} navigation">{previous}{following}</nav>\n'
                f"</article>"
            )
        sections.append(
            f'<section class="street" aria-labelledby="street-{group_index}">\n'
            f'<h2 id="street-{group_index}">{_esc(first_page.street_title)}</h2>\n'
            f'<div class="decisions">{"".join(decisions)}</div>\n'
            "</section>"
        )
    return (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{heading}</title>\n<style>\n{_STYLE}</style>\n</head>\n<body>\n"
        f"<h1>{heading}</h1>\n"
        f'<nav class="streets" aria-label="Streets">{street_nav}</nav>\n'
        + '<main class="timeline">\n'
        + "\n".join(sections)
        + "\n</main>\n</body>\n</html>\n"
    )


def _decision_frames(contexts: ReplayContexts, frame_index: int) -> list[int]:
    """The decision frames from the start up to and including ``frame_index``.

    Frames that wait for no action (phase markers, the end of the hand) are not
    decision spots and are skipped, exactly like the share dialog labels them;
    the selected frame itself must wait for an action or the export refuses.
    """
    selected = contexts.at(frame_index)
    if selected is None:
        raise HtmlRefused([f"frame {frame_index} does not exist (the replay has {len(contexts)} frames)"])
    if selected.next_action is None:
        raise HtmlRefused([f"frame {frame_index} waits for no action (phase {selected.phase}): no decision to export"])
    frames = []
    for context in contexts.all():
        if context.frame_index > frame_index:
            break
        if context.next_action is not None:
            frames.append(context.frame_index)
    return frames


def render_spot_html(
    hand: Any,
    frame_index: int,
    options: HtmlOptions | None = None,
    export_options: ExportOptions | None = None,
    *,
    hero: str | None = None,
    model: Any = None,
    cancel: Callable[[], bool] | None = None,
) -> HtmlDocument:
    """Render the offline HTML replay of the decisions up to ``frame_index``.

    Every decision frame from the start of the hand to the selected one becomes
    one page: the #1117 anonymous PNG of that frame's cutoff and the #1111
    allowlisted caption of the same prefix. Nothing past the selected decision
    is embedded. :class:`PrefixRefused`, :class:`ExportRefused`,
    :class:`PngRefused`, :class:`RenderError` and :class:`RenderCancelled`
    from the lower layers propagate unchanged; :class:`HtmlRefused` covers the
    HTML-specific rules (no decision, size ceiling, write failures).

    Runs on the GUI thread, serially -- see the module docstring. ``hero``
    threads a caller-resolved hero through to both renderers, like the share
    dialog does; the hand is only read, never mutated.
    """
    # Lazy imports: replay_png and replay_render import GuiReplayer, which
    # imports the share dialog -- a top-level import here would be circular the
    # moment a dialog wires this module in (the hand_share_dialog precedent).
    from fpdb_3_legacy.replay_png import PngOptions, render_spot_png
    from fpdb_3_legacy.replay_render import RenderCancelled, build_replay_model

    options = options or HtmlOptions()
    effective_export = export_options or ExportOptions(hero_cards=options.hero_cards)
    started = time.monotonic()
    if model is None:
        model = build_replay_model(hand, info="")
    contexts = ReplayContexts(hand, model.states, model.steps)
    if not contexts.consistent:
        reasons = [f"the replay timeline disagrees with the hand: {d}" for d in contexts.hand_diagnostics]
        raise HtmlRefused(reasons or ["the replay timeline is inconsistent with the hand"])
    frames = _decision_frames(contexts, frame_index)
    if not frames:
        raise HtmlRefused(["the selected prefix contains no decision frame to export"])

    png_options = PngOptions(
        logical_width=options.logical_width,
        logical_height=options.logical_height,
        dpr=options.dpr,
    )
    pages: list[HtmlPage] = []
    last_view: PublicHandView | None = None
    image_bytes = 0
    for index, frame in enumerate(frames):
        if cancel is not None and cancel():
            raise RenderCancelled("cancelled before the next frame")
        cutoff: DecisionCutoff = decision_cutoff(hand, model.states, model.steps, frame)
        last_view = prefix_view(hand, cutoff, effective_export, hero=hero)
        caption = render_export(last_view, "text")
        spot = render_spot_png(hand, cutoff, png_options, effective_export, cancel=cancel, hero=hero)
        image_bytes += spot.memory_bytes
        street_title = _STREET_TITLES.get(cutoff.street, cutoff.street.capitalize())
        pages.append(
            HtmlPage(
                anchor=f"f{index}",
                street=cutoff.street,
                street_title=street_title,
                caption=caption,
                png=spot.png_bytes(),
            )
        )
        if index == 0 and len(pages[0].png) * len(frames) > options.max_bytes:
            # Early size warning: the first frame is a lower bound of the total,
            # so exceeding the ceiling here refuses before rendering the rest.
            estimate = len(pages[0].png) * len(frames)
            raise HtmlRefused(_size_reasons(estimate, len(frames), options.max_bytes, estimated=True))

    if last_view is None:
        # frames is non-empty, so the loop above always ran; the explicit raise
        # keeps the invariant true under python -O, where an assert would vanish.
        raise HtmlRefused(["the export produced no frame to title the document with"])
    document = assemble_html(pages, title=options.title or last_view.title)
    byte_count = len(document.encode("utf-8"))
    if byte_count > options.max_bytes:
        raise HtmlRefused(_size_reasons(byte_count, len(pages), options.max_bytes, estimated=False))
    return HtmlDocument(
        html=document,
        filename=suggested_filename(last_view, "html"),
        page_count=len(pages),
        byte_count=byte_count,
        image_bytes=image_bytes,
        elapsed_ms=(time.monotonic() - started) * 1000.0,
    )
