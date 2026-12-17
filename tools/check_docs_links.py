#!/usr/bin/env python3
"""Check every local reference in the repository's Markdown (#1129).

A guide that links to `fair-play.md#rooms` promises two things: that the file is
there, and that it has a section whose anchor is `rooms`. Nothing in a normal test
run notices when either stops being true -- a renamed heading leaves a link that
looks fine in the source and lands nowhere in the reader -- so this checks both,
and the shape of the reference as well.

What is checked:

* **local files** -- a relative path that does not exist is reported with the file
  it was written in and the target it named. An existing *directory* is honoured,
  because a reader opens its listing; ``--strict`` reports those too, since an
  offline bundle has no listing to open;
* **fragments** -- the anchor must match a heading of the target file, using the
  same slug rule a Markdown reader uses (lowercase, punctuation dropped, spaces to
  hyphens, `-1`/`-2` for repeated headings), so a heading with accents, `_` or a
  question mark resolves the way the reader resolves it;
* **same-page anchors** -- `#section` in the page itself goes through the same rule;
* **images** -- `![alt](path)` is resolved like a link, because a missing screenshot
  is a broken guide even though it renders as alt text;
* **boundaries** -- a reference may not escape the repository, follow a symlink out
  of it, or name an absolute filesystem path. `%20`-encoded paths are decoded
  before resolution, as a browser would;
* **schemes** -- `http`, `https` and `mailto` are accepted and *never fetched*: this
  runs offline. Any other scheme (`file:`, `ftp:`, `javascript:`) is reported.

A remote image is reported separately from broken local ones, because "nobody
checked this" is a different statement from "this is broken": the check exists to
make the second impossible, not to pretend the first is empty.

    python tools/check_docs_links.py                 # whole repository
    python tools/check_docs_links.py docs/ README.md # some paths
    python tools/check_docs_links.py --check         # exit 1 when anything is broken

Runs without Qt, without Node and without the network, so it belongs in the same
job as the other static gates. Exit status is 0 when clean, 1 when a reference is
broken or escapes the repository, 2 on a usage error.
"""

from __future__ import annotations

import argparse
import re
import sys
import unicodedata
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parent.parent

#: Schemes a reference may use without this tool fetching anything.
REMOTE_SCHEMES: tuple[str, ...] = ("http", "https", "mailto")

#: Directories never scanned: they hold generated output, vendored code, a second
#: copy of this repository inside a worktree, or references that are broken on
#: purpose (`tests/fixtures/docs_links`, the invalid half of the checker's own corpus).
SKIPPED_PARTS: frozenset[str] = frozenset(
    {".git", ".venv", "dist", "build", "node_modules", "__pycache__", ".claude", ".vibe", "fixtures"},
)

#: A Markdown inline link or image: ``[text](target)`` / ``![alt](target)``.
_INLINE = re.compile(r"!?\[(?P<text>[^\]]*)\]\((?P<target><[^>]*>|[^)\s]+)(?:\s+\"[^\"]*\")?\)")

#: A reference-style definition: ``[id]: target``.
_DEFINITION = re.compile(r"^ {0,3}\[(?P<id>[^\]]+)\]:\s*(?P<target><[^>]*>|\S+)", re.MULTILINE)

#: An ATX heading: ``## Title``, with the optional closing run of ``#``.
_HEADING = re.compile(r"^ {0,3}(?P<hashes>#{1,6})\s+(?P<text>.*?)\s*#*\s*$", re.MULTILINE)

#: A fenced code block, whose contents are never a reference.
_FENCE = re.compile(r"^(?P<fence>```+|~~~+).*?^(?P=fence)\s*$", re.MULTILINE | re.DOTALL)

#: An inline code span. A link written inside one is an example, not a reference:
#: the reader sees the syntax, so the checker must not resolve it.
_INLINE_CODE = re.compile(r"`[^`\n]+`")


@dataclass(frozen=True)
class Reference:
    """One link, image or anchor found in a file, and where it was written."""

    source: Path
    line: int
    target: str


@dataclass(frozen=True)
class Problem:
    """A reference that cannot be honoured, with the reason it cannot."""

    source: Path
    line: int
    target: str
    reason: str

    def render(self) -> str:
        where = f"{display_path(self.source)}:{self.line}"
        return f"{where}: {self.target!r} — {self.reason}"


def display_path(path: Path) -> str:
    """A path as a reader of the report wants it: relative to the repository when it is inside."""
    try:
        return str(path.resolve().relative_to(ROOT))
    except ValueError:
        return str(path)


def slugify(heading: str) -> str:
    """The anchor a Markdown reader generates for one heading.

    GitHub's rule, which this repository's guides are written against: lowercase,
    drop everything that is not a letter, a digit, a space, a hyphen or an
    underscore, then turn spaces into hyphens. Accented letters are kept, which is
    why a heading in French still has a reachable anchor.
    """
    text = heading.strip().lower()
    kept = []
    for character in text:
        category = unicodedata.category(character)
        if character in " -_" or category[0] in ("L", "N", "M"):
            kept.append(character)
        elif character.isspace():
            kept.append(" ")
    return "".join(kept).strip().replace(" ", "-")


def anchors_of(path: Path) -> set[str]:
    """Every anchor a reader can reach in ``path``, duplicates numbered like GitHub."""
    # Inline code stays: a heading keeps its backticks' text in its anchor, and
    # `### Hand strength (`strength`)` must resolve the way the reader writes it.
    text = strip_fences(_read(path))
    seen: dict[str, int] = {}
    anchors: set[str] = set()
    for match in _HEADING.finditer(text):
        base = slugify(match.group("text"))
        if base in seen:
            seen[base] += 1
            anchors.add(f"{base}-{seen[base]}")
        else:
            seen[base] = 0
            anchors.add(base)
    # An explicit HTML anchor is reachable too, and a few guides use one.
    anchors.update(re.findall(r'<a\s+(?:name|id)="([^"]+)"', text))
    return anchors


def strip_fences(text: str) -> str:
    """The text with fenced code blocks blanked, keeping their line count."""
    return _FENCE.sub(lambda match: "\n" * match.group(0).count("\n"), text)


def strip_code(text: str) -> str:
    """The text with its code blanked, so nothing written as code is ever a reference.

    Fenced blocks keep their line count (the reported line numbers stay true) and
    inline spans are removed whole, which is what makes a guide free to show the
    syntax of a link without the checker resolving the example.
    """
    return strip_fences(_INLINE_CODE.sub("", text))


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def references_in(path: Path) -> Iterator[Reference]:
    """Every link, image and reference definition of one file, with its line number."""
    text = strip_code(_read(path))
    for match in _INLINE.finditer(text):
        target = match.group("target").strip("<>")
        if target:
            yield Reference(path, text.count("\n", 0, match.start()) + 1, target)
    for match in _DEFINITION.finditer(text):
        target = match.group("target").strip("<>")
        # A definition whose target is a bare word is not a reference but a
        # footnote-style marker; only a path, a URL or an anchor is one.
        if target and ("/" in target or "." in target or target.startswith("#")):
            yield Reference(path, text.count("\n", 0, match.start()) + 1, target)


@dataclass(frozen=True)
class Resolution:
    """What a reference points at, or why it cannot be followed."""

    #: The file it names; ``None`` for a same-page anchor or a refused reference.
    path: Path | None = None
    #: The fragment it asks for, ``""`` when it asks for none.
    fragment: str = ""
    #: Why the reference cannot be honoured, ``None`` when it can.
    problem: str | None = None


def _scheme_problem(scheme: str) -> str | None:
    """Why a reference with a scheme may not be followed here, or ``None`` when it may."""
    if scheme.lower() in REMOTE_SCHEMES:
        # Accepted and never fetched: this check promises nothing about a remote page.
        return None
    return f"unsupported scheme {scheme!r}"


def resolve(source: Path, target: str) -> Resolution:
    """Resolve ``target`` written in ``source``, as the reader would."""
    if target.startswith("#"):
        return Resolution(fragment=target[1:])
    parts = urlsplit(target)
    if parts.scheme:
        return Resolution(problem=_scheme_problem(parts.scheme))
    if target.startswith("/"):
        return Resolution(problem="absolute filesystem path; references must be relative to the repository")
    decoded = unquote(parts.path)
    if not decoded:
        return Resolution(fragment=parts.fragment)
    candidate = (source.parent / decoded).resolve()
    if not _inside_repository(candidate):
        return Resolution(problem="resolves outside the repository")
    return Resolution(path=candidate, fragment=parts.fragment)


def _inside_repository(path: Path) -> bool:
    try:
        path.relative_to(ROOT)
    except ValueError:
        return False
    return True


def _file_problem(path: Path | None, *, fragment: str, strict: bool) -> str | None:
    """Whether the file a reference names can be opened, and whether a directory is enough."""
    if path is None:
        return None
    if not path.exists():
        return "no such file"
    if not path.is_dir():
        return None
    if fragment:
        return "an anchor was asked of a directory"
    return "a directory has no page to open offline" if strict else None


def _fragment_problem(target_file: Path, fragment: str) -> str | None:
    """Whether the section a reference names exists in the file it names."""
    if not fragment:
        return None
    if not _is_markdown(target_file):
        return "an anchor was asked of a file that is not Markdown"
    if fragment in anchors_of(target_file):
        return None
    return f"no section anchored {fragment!r} in {target_file.name}"


def check_reference(reference: Reference, *, strict: bool = False) -> Problem | None:
    """One reference, checked. ``None`` when it is honoured (or legitimately remote)."""
    resolution = resolve(reference.source, reference.target)
    if resolution.problem is not None:
        # A remote reference never reaches here: it is accepted, and never fetched.
        return _problem(reference, resolution.problem)
    reason = _file_problem(resolution.path, fragment=resolution.fragment, strict=strict)
    if reason is not None:
        return _problem(reference, reason)
    target_file = reference.source if resolution.path is None else resolution.path
    reason = _fragment_problem(target_file, resolution.fragment)
    if reason is not None:
        return _problem(reference, reason)
    return None


def _problem(reference: Reference, reason: str) -> Problem:
    """The report line for one reference and the reason it cannot be honoured."""
    return Problem(reference.source, reference.line, reference.target, reason)


def _is_markdown(path: Path) -> bool:
    return path.suffix.lower() in (".md", ".markdown")


def markdown_files(paths: Iterable[Path]) -> Iterator[Path]:
    """Every Markdown file under the given paths, skipping generated trees."""
    for path in paths:
        if path.is_file() and _is_markdown(path):
            yield path
        elif path.is_dir():
            for candidate in sorted(path.rglob("*.md")):
                if any(part in SKIPPED_PARTS for part in candidate.parts):
                    continue
                yield candidate


def check_files(files: Iterable[Path], *, strict: bool = False) -> list[Problem]:
    """Every problem of every given file, in reading order."""
    problems: list[Problem] = []
    for file in files:
        for reference in references_in(file):
            problem = check_reference(reference, strict=strict)
            if problem is not None:
                problems.append(problem)
    return problems


def remote_images(files: Iterable[Path]) -> list[Reference]:
    """Images hosted elsewhere: reported, never fetched."""
    found: list[Reference] = []
    for file in files:
        text = strip_code(_read(file))
        for match in re.finditer(r"!\[[^\]]*\]\((?P<target><[^>]*>|\S+?)\)", text):
            target = match.group("target").strip("<>")
            if urlsplit(target).scheme.lower() in REMOTE_SCHEMES:
                found.append(Reference(file, text.count("\n", 0, match.start()) + 1, target))
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check local links, anchors and images in Markdown, offline.",
    )
    parser.add_argument("paths", nargs="*", type=Path, help="files or directories to check (default: the repository)")
    parser.add_argument("--check", action="store_true", help="exit 1 when a reference is broken")
    parser.add_argument("--remotes", action="store_true", help="also list the remote references that were not fetched")
    parser.add_argument("--strict", action="store_true", help="also report links to an existing directory")
    arguments = parser.parse_args(argv)

    roots = [root if root.is_absolute() else (ROOT / root) for root in arguments.paths] or [ROOT]
    for root in roots:
        if not root.exists():
            parser.error(f"no such path: {root}")
    files = list(markdown_files(roots))
    if not files:
        parser.error("no Markdown file found in the given paths")

    problems = check_files(files, strict=arguments.strict)
    for problem in problems:
        print(problem.render())
    if arguments.remotes:
        for reference in remote_images(files):
            where = f"{display_path(reference.source)}:{reference.line}"
            print(f"{where}: {reference.target!r} — remote image, not fetched")

    print(f"\n{len(files)} Markdown file(s), {len(problems)} broken reference(s).")
    return 0 if not problems or not arguments.check else 1


if __name__ == "__main__":
    sys.exit(main())
