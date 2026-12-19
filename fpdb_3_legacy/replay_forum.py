"""Copy-paste-ready forum text for a public replay spot (#1119).

Parent epic #1108. This module extends the #400 renderers
(:mod:`fpdb_3_legacy.hand_share`) through the #1113 prefix
(:func:`fpdb_3_legacy.replay_prefix.prefix_view`) and the #1111 allowlist
(:mod:`fpdb_3_legacy.replay_share`): the hand body is ``render_export()`` of
the very ``PublicHandView`` the visual preview shows, so amounts, seat aliases
and truncation match the preview by construction. What this module adds is
only the forum packaging around that body:

* an optional user-supplied **note** and **public link**, validated and
  escaped per format -- markup in a note can never open a forum tag, and a
  link must be an absolute http(s) URL with a public host: no local paths,
  no loopback or private hosts, no credentials, no markup breakers;
* an optional user-supplied public **image** URL; without one, the copy
  explains how to attach the exported PNG manually, because classic forums
  do not host HTML. No automatic upload ever happens -- this module performs
  no network I/O -- and no unusable image link is ever emitted;
* every format is produced from the same view: ``bbcode``, ``markdown`` and
  a **plain-text fallback** (:meth:`ForumCopy.for_format` falls back to text
  for anything a destination does not render).

Which destinations are verified and which remain untested is documented in
``docs/replay-forum.md``. The dialog wiring (#1118) and the PNG export
(#1117) are separate issues that consume this module.
"""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from typing import Any, Final
from urllib.parse import urlsplit

from fpdb_3_legacy.hand_share import _ESCAPES
from fpdb_3_legacy.replay_prefix import DecisionCutoff, prefix_view
from fpdb_3_legacy.replay_share import FORMATS, ExportOptions, PublicHandView, render_export

#: Characters that would break a URL out of its markup embedding or are not
#: valid unencoded in one: whitespace, controls and the markup breakers.
_URL_BREAKERS: Final = frozenset('[]<>"\\`')

#: Where a link may not point: local names and non-public addresses.
_LOCAL_HOST_SUFFIXES: Final = (".localhost", ".local", ".internal")

#: The manual-attachment explanation, per format, for destinations that do
#: not host HTML and are given no public image URL.
_ATTACH_NOTE: Final = {
    "text": "Attach the exported PNG to this post: this destination does not host HTML.",
    "markdown": "*Attach the exported PNG to this post; this destination does not host HTML.*",
    "bbcode": "[i]Attach the exported PNG to this post; this forum does not host HTML.[/i]",
}


class ForumRefused(ValueError):
    """The forum copy was refused: a user-supplied part is unusable, with reasons."""

    def __init__(self, reasons: list[str]) -> None:
        super().__init__("; ".join(reasons))
        self.reasons: tuple[str, ...] = tuple(reasons)


@dataclass(frozen=True)
class ForumOptions:
    """The user-supplied parts of a forum post. Everything is optional.

    ``link`` and ``image`` must be absolute public http(s) URLs; ``note`` is
    free text, escaped per format. Nothing here is ever uploaded anywhere.
    """

    link: str | None = None
    note: str | None = None
    image: str | None = None

    def __post_init__(self) -> None:
        for name in ("link", "note", "image"):
            value = getattr(self, name)
            if value is not None and not isinstance(value, str):
                msg = f"{name} must be a string or None, not {type(value).__name__}"
                raise ValueError(msg)


@dataclass(frozen=True)
class ForumCopy:
    """Copy-paste-ready forum text for one public spot, in every format.

    ``text`` is the plain-text fallback for destinations that render no
    markup; ``markdown`` and ``bbcode`` carry the same content with the
    format's own tags.
    """

    text: str
    markdown: str
    bbcode: str

    def for_format(self, format: str) -> str:  # pylint: disable=redefined-builtin  # #400's vocabulary names this field "format"
        """The body for *format*, falling back to plain text for anything else."""
        return {"text": self.text, "markdown": self.markdown, "bbcode": self.bbcode}.get(format, self.text)


def _public_url(value: Any, field: str, reasons: list[str]) -> str | None:  # pylint: disable=too-many-return-statements  # fail-fast validation chain: each return is one distinct refusal reason, nesting would hide them
    """Validate a user-supplied public URL; append a reason and return None when unusable."""
    if not isinstance(value, str) or not value:
        reasons.append(f"the {field} must be a non-empty string")
        return None
    if any(ord(char) < 0x21 or ord(char) == 0x7F or char in _URL_BREAKERS for char in value):
        reasons.append(f"the {field} contains whitespace, controls or markup characters")
        return None
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https"):
        reasons.append(f"the {field} must be an absolute http(s) URL, not {value!r}")
        return None
    host = parts.hostname
    if not host:
        reasons.append(f"the {field} has no host")
        return None
    if parts.username or parts.password:
        reasons.append(f"the {field} carries credentials, which are private identifiers")
        return None
    lowered = host.lower()
    if lowered == "localhost" or lowered.endswith(_LOCAL_HOST_SUFFIXES):
        reasons.append(f"the {field} points at a local host ({host!r})")
        return None
    try:
        address = ipaddress.ip_address(lowered)
    except ValueError:
        return value  # a public domain name
    if (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_reserved
        or address.is_unspecified
    ):
        reasons.append(f"the {field} points at a private or local address ({host!r})")
        return None
    return value


def _check_note(note: Any, reasons: list[str]) -> None:
    """A note is free text, but control characters would break the post's structure."""
    if note is None:
        return
    if not isinstance(note, str):
        reasons.append("the note must be a string")
    elif any(ord(char) < 0x20 or ord(char) == 0x7F for char in note):
        reasons.append("the note contains control characters (a newline would break the post)")


def _link_line(format: str, link: str) -> str:  # pylint: disable=redefined-builtin  # #400's vocabulary
    if format == "markdown":
        return f"[{link}](<{link}>)"
    if format == "bbcode":
        return f"[url={link}]{link}[/url]"
    return f"Link: {link}"


def _image_line(format: str, image: str) -> str:  # pylint: disable=redefined-builtin  # #400's vocabulary
    if format == "markdown":
        return f"![spot](<{image}>)"
    if format == "bbcode":
        return f"[img]{image}[/img]"
    return f"Image: {image}"


def _head_lines(format: str, note: str | None, link: str | None) -> list[str]:  # pylint: disable=redefined-builtin
    lines: list[str] = []
    if note is not None:
        lines += [_ESCAPES[format](note), ""]
    if link is not None:
        lines += [_link_line(format, link), ""]
    return lines


def _tail_lines(format: str, image: str | None) -> list[str]:  # pylint: disable=redefined-builtin
    if image is not None:
        return ["", _image_line(format, image)]
    return ["", _ATTACH_NOTE[format]]


def forum_copy(view: PublicHandView, options: ForumOptions | None = None) -> ForumCopy:
    """Copy-paste-ready forum text for the public spot *view* shows, in every format.

    The hand body is ``render_export()`` of the very view the visual preview
    shows, so amounts, seat aliases and truncation match it by construction.
    User-supplied parts are validated (:class:`ForumRefused`, every reason)
    and escaped per format with #400's escapes; nothing is uploaded and no
    local path or private identifier can be emitted.
    """
    if not isinstance(view, PublicHandView):
        msg = f"forum_copy takes a PublicHandView, not {type(view).__name__}: build it with prefix_view() or build_export_view()"
        raise TypeError(msg)
    options = options or ForumOptions()
    reasons: list[str] = []
    link = _public_url(options.link, "link", reasons) if options.link is not None else None
    image = _public_url(options.image, "image", reasons) if options.image is not None else None
    _check_note(options.note, reasons)
    if reasons:
        raise ForumRefused(reasons)
    bodies: dict[str, str] = {}
    for format in FORMATS:  # pylint: disable=redefined-builtin  # #400's vocabulary
        head = _head_lines(format, options.note, link)
        tail = _tail_lines(format, image)
        body = render_export(view, format).rstrip("\n")
        bodies[format] = "\n".join([*head, body, *tail]) + "\n"
    return ForumCopy(text=bodies["text"], markdown=bodies["markdown"], bbcode=bodies["bbcode"])


def spot_forum_copy(
    hand: Any,
    cutoff: DecisionCutoff,
    options: ForumOptions | None = None,
    export_options: ExportOptions | None = None,
) -> ForumCopy:
    """The forum copy of one public spot: :func:`prefix_view` then :func:`forum_copy`.

    This is the path the share dialog (#1118) takes: the selected decision
    becomes the #1113 prefix, the prefix becomes the #1111 view, and the view
    becomes copy-paste-ready forum text in every format.
    """
    return forum_copy(prefix_view(hand, cutoff, export_options), options)
