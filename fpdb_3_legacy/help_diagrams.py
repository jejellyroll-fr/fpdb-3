"""Build-time Mermaid rendering for the offline help guides (#1131, parent #1126).

The guides are authored in ``docs/`` as Markdown and may carry fenced Mermaid
blocks. A player machine must never need Node.js, a browser or a Mermaid
runtime, so the fences are rendered to local images **at documentation build
time only**, in a staging directory -- the authoring sources in ``docs/`` are
never modified:

1. :func:`stage_diagrams` copies the docs tree into a staging directory,
   renders every Mermaid fence to an image beside the staged page and rewrites
   the fence there into an ``![alt](image)`` reference with descriptive
   alternative text. Surrounding links and ordinary code fences are preserved
   byte for byte.
2. The existing manifest build then runs against the staging tree::

       python tools/build_help_diagrams.py
       python tools/build_help_manifest.py --docs build/help-staging

   so ``fpdb_3_legacy/help_manifest.py`` needs no change: it already collects
   every image a reached page names.

Rendering prefers **Qt-compatible SVG** and falls back to **PNG** when the
SVG uses browser-only features (:func:`is_qt_compatible_svg` rejects
``foreignObject`` labels, scripts and external references -- Mermaid files
flowchart labels into ``foreignObject``, which Qt's SVG parser drops). The
reader loads both through ``QImage``.

The renderer is the pinned Mermaid CLI (:data:`PINNED_MERMAID_CLI`), installed
on demand with ``npm ci`` from the committed lockfile in ``tools/mermaid/``
into a gitignored toolchain directory -- reproducible, and never shipped to
players. Rendered images are cached under a key of the diagram source, the
toolchain fingerprint (CLI, Mermaid, Node and browser versions), the Mermaid
config (theme) and the font stack, so a build re-renders only what changed.
``--check`` validates that every fence in ``docs/`` has a fresh staged output
for release.

Nothing here runs at import time and no test needs Node: the renderer and the
fingerprint are injected, so ordinary Python jobs never set up a browser.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess  # nosec B404  # bound usage: pinned toolchain only, argv lists, no shell
import tempfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

#: The npm package that provides the ``mmdc`` renderer, and the exact version
#: this build pins. The committed lockfile in ``tools/mermaid/`` pins every
#: transitive dependency with its integrity hash.
MERMAID_CLI_PACKAGE: Final = "@mermaid-js/mermaid-cli"
PINNED_MERMAID_CLI: Final = "12.2.0"

#: Where the committed npm manifest lives, relative to the repository root.
TOOLCHAIN_MANIFEST_DIR: Final = Path("tools") / "mermaid"

#: Default gitignored directories, relative to the repository root.
DEFAULT_TOOLCHAIN_DIR: Final = Path("build") / "mermaid-toolchain"
DEFAULT_CACHE_DIR: Final = Path("build") / "help-diagrams-cache"
DEFAULT_STAGING_DIR: Final = Path("build") / "help-staging"

#: The font stack diagrams are rendered with. It is pinned so the output does
#: not depend on whatever fonts a build machine happens to have, and it is part
#: of the cache key.
FONT_FAMILY: Final = "Helvetica, Arial, sans-serif"

#: The Mermaid config every diagram is rendered with. ``htmlLabels: false``
#: and ``useMaxWidth: false`` push Mermaid towards plain SVG text and a numeric
#: width, both of which Qt handles; the SVG is still validated before it is
#: kept (:func:`is_qt_compatible_svg`). The whole config is part of the cache
#: key, so a theme change re-renders everything.
MERMAID_CONFIG: Final[dict[str, Any]] = {
    "securityLevel": "strict",
    "theme": "default",
    "flowchart": {"htmlLabels": False, "useMaxWidth": False},
    "sequence": {"useMaxWidth": False},
    "themeVariables": {"fontFamily": FONT_FAMILY},
}

#: Background the images are rendered on.
BACKGROUND: Final = "white"

#: Browser executables tried in order when no override is given. When none is
#: found, puppeteer's own pinned Chromium download is used instead.
BROWSER_CANDIDATES: Final[tuple[str, ...]] = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/usr/bin/google-chrome",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
)

#: Browser-only SVG features Qt's parser cannot render. A diagram whose SVG
#: carries any of them is re-rendered as PNG instead.
_QT_UNSUPPORTED_SVG: Final[tuple[re.Pattern[str], ...]] = (
    re.compile(r"<\s*foreignObject", re.IGNORECASE),
    re.compile(r"<\s*script", re.IGNORECASE),
    re.compile(r"<\s*iframe", re.IGNORECASE),
    re.compile(r"<\s*embed", re.IGNORECASE),
    re.compile(r"<\s*object", re.IGNORECASE),
    re.compile(r"javascript:", re.IGNORECASE),
    re.compile(r"(?:href|src|xlink:href)\s*=\s*[\"']\s*(?:https?:)?//", re.IGNORECASE),
)

_FENCE_LINE: Final = re.compile(r"^ {0,3}(?P<fence>`{3,}|~{3,})(?P<info>.*)$")
_QUOTED_LABEL: Final = re.compile(r"\"([^\"\n]+)\"")
_COMMENT: Final = re.compile(r"^\s*%%\s*(?P<text>.*)$")


class DiagramsError(Exception):
    """A diagram could not be staged; carries the source and the diagram."""

    def __init__(self, source: Path, diagram: str, detail: str) -> None:
        self.source = source
        self.diagram = diagram
        self.detail = detail
        super().__init__(f"{source}: diagram failed: {detail}\n--- diagram ---\n{diagram}\n----------------")


class ToolchainError(Exception):
    """The pinned Mermaid CLI could not be installed or executed."""


@dataclass(frozen=True)
class MermaidFence:
    """One fenced Mermaid block in a Markdown source."""

    path: Path  # relative to the docs root, as written
    index: int  # 0-based position among the file's Mermaid fences
    source: str  # the diagram definition, without the fences
    first_line: int  # 1-based line of the opening fence
    last_line: int  # 1-based line of the closing fence


@dataclass(frozen=True)
class StagedDiagram:
    """What one fence became in the staging tree."""

    fence: MermaidFence
    image: str  # image file name beside the staged page
    format: str  # "svg" or "png"
    alt: str
    cache_hit: bool


@dataclass
class StagingReport:
    """The outcome of one staging run."""

    staging_dir: Path
    diagrams: list[StagedDiagram] = field(default_factory=list)
    rewritten_files: int = 0

    @property
    def rendered(self) -> int:
        return sum(1 for diagram in self.diagrams if not diagram.cache_hit)

    @property
    def cache_hits(self) -> int:
        return sum(1 for diagram in self.diagrams if diagram.cache_hit)


# ---------------------------------------------------------------------------
# Fence discovery and description
# ---------------------------------------------------------------------------


def find_fences(text: str, path: Path = Path(".")) -> list[MermaidFence]:
    """Every Mermaid fence in *text*, in reading order.

    A small CommonMark-style state machine: a fence opens on 3+ backticks or
    tildes with an info string, and only a matching closing fence ends it, so a
    `` ```mermaid `` line inside an ordinary code fence is content, not a
    diagram. Only fences whose info string is exactly ``mermaid`` are returned.
    """
    fences: list[MermaidFence] = []
    open_line = 0
    open_char = ""
    open_len = 0
    is_mermaid = False
    body: list[str] = []
    for number, line in enumerate(text.splitlines(), start=1):
        match = _FENCE_LINE.match(line)
        if open_line == 0:
            if match:
                open_line = number
                open_char = match.group("fence")[0]
                open_len = len(match.group("fence"))
                is_mermaid = match.group("info").strip() == "mermaid"
                body = []
            continue
        if (
            match
            and match.group("fence")[0] == open_char
            and len(match.group("fence")) >= open_len
            and not match.group("info").strip()
        ):
            if is_mermaid:
                fences.append(
                    MermaidFence(
                        path=path,
                        index=len(fences),
                        source="".join(body),
                        first_line=open_line,
                        last_line=number,
                    )
                )
            open_line = 0
            body = []
            continue
        body.append(line + "\n")
    return fences


def describe_diagram(fence: MermaidFence) -> str:
    """Descriptive alternative text for a staged diagram.

    Deterministic: the diagram kind, the page it lives in, and the first
    quoted label or comment when the source carries one.
    """
    kind = "diagram"
    label = ""
    for line in fence.source.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        comment = _COMMENT.match(stripped)
        if comment and not label:
            label = comment.group("text").strip()
            continue
        if kind == "diagram":
            kind = stripped.split()[0] if stripped.split() else "diagram"
        quoted = _QUOTED_LABEL.search(stripped)
        if quoted and not label:
            label = quoted.group(1)
    where = fence.path.as_posix()
    alt = f"{kind} diagram in {where}"
    if label:
        alt += f": {label}"
    return " ".join(alt.split())


# ---------------------------------------------------------------------------
# Cache key
# ---------------------------------------------------------------------------


def cache_key(diagram_source: str, fingerprint: str) -> str:
    """The cache key of one diagram: its source plus the toolchain fingerprint.

    The fingerprint carries the CLI, Mermaid, Node and browser versions, the
    Mermaid config (theme) and the font stack, so a toolchain, theme or font
    change re-renders every diagram while an unchanged build reuses the cache.
    """
    digest = hashlib.sha256()
    digest.update(diagram_source.encode("utf-8"))
    digest.update(b"\x00")
    digest.update(fingerprint.encode("utf-8"))
    return digest.hexdigest()


# ---------------------------------------------------------------------------
# Qt-compatible SVG validation
# ---------------------------------------------------------------------------


def is_qt_compatible_svg(data: bytes) -> bool:
    """Whether an SVG avoids the browser-only features Qt's parser drops.

    Mermaid files flowchart labels into ``foreignObject`` HTML, which Qt's SVG
    parser rejects (the labels silently disappear); scripts and external
    references must never reach a player machine either. A diagram whose SVG
    carries any of these is re-rendered as PNG.
    """
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    if "<svg" not in text:
        return False
    return not any(pattern.search(text) for pattern in _QT_UNSUPPORTED_SVG)


# ---------------------------------------------------------------------------
# The pinned toolchain
# ---------------------------------------------------------------------------


def _run(
    command: list[str], *, env: dict[str, str] | None = None, cwd: Path | None = None
) -> subprocess.CompletedProcess[str]:
    merged = dict(os.environ)
    if env:
        merged.update(env)
    # The executable is the pinned Mermaid CLI that npm ci installed from the
    # committed lockfile (or node/npm on PATH); every value travels as one argv
    # list entry with no shell and the image format is validated, so no value
    # can inject a command. The single nosemgrep line below lists every Semgrep
    # audit rule that flags subprocess.run with a non-literal argv: a nosemgrep
    # comment only applies to the line immediately after it, so the IDs must
    # share one comma-separated comment directly above the call. The call stays
    # on one line (check=False explicit for pylint W1510) so that comment covers
    # both the call line and the argv line; do not split it across lines.
    # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit, python.lang.security.audit.dangerous-subprocess-use-tainted-env-args.dangerous-subprocess-use-tainted-env-args, python.lang.security.dangerous-subprocess-use.dangerous-subprocess-use
    return subprocess.run(command, capture_output=True, text=True, env=merged, cwd=cwd, check=False)  # noqa: S603  # nosec B603


def _version_output(command: list[str]) -> str:
    result = _run(command)
    return result.stdout.strip() if result.returncode == 0 else ""


class MermaidToolchain:
    """The pinned Mermaid CLI, installed on demand into a gitignored directory.

    Installation is a reproducible ``npm ci`` from the committed lockfile, so
    the exact CLI, Mermaid and puppeteer versions -- with their integrity
    hashes -- are the ones the repository pinned. When a system browser is
    found, puppeteer's own Chromium download is skipped and the browser is
    recorded in the fingerprint; otherwise puppeteer's pinned Chromium is
    downloaded on first use.
    """

    def __init__(
        self,
        toolchain_dir: Path,
        *,
        manifest_dir: Path,
        browser: str | None = None,
    ) -> None:
        self.dir = Path(toolchain_dir)
        self.manifest_dir = Path(manifest_dir)
        self._browser = browser
        self._fingerprint: str | None = None

    @property
    def mmdc(self) -> Path:
        return self.dir / "node_modules" / ".bin" / "mmdc"

    def browser(self) -> str | None:
        """The browser executable to drive, or ``None`` for puppeteer's own."""
        if self._browser:
            return self._browser
        for candidate in (os.environ.get("PUPPETEER_EXECUTABLE_PATH"), os.environ.get("FPDB_MERMAID_BROWSER")):
            if candidate and Path(candidate).is_file():
                return candidate
        for candidate in BROWSER_CANDIDATES:
            if Path(candidate).is_file():
                return candidate
        return None

    def ensure_installed(self) -> None:
        """Install the pinned CLI with ``npm ci`` when it is not present yet."""
        if self.mmdc.is_file():
            return
        package_json = self.manifest_dir / "package.json"
        lockfile = self.manifest_dir / "package-lock.json"
        if not package_json.is_file() or not lockfile.is_file():
            raise ToolchainError(f"the pinned npm manifest is missing from {self.manifest_dir}")
        self.dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(package_json, self.dir / "package.json")
        shutil.copy2(lockfile, self.dir / "package-lock.json")
        env = {"PUPPETEER_SKIP_DOWNLOAD": "1"} if self.browser() else {}
        result = _run(["npm", "ci", "--no-audit", "--no-fund"], env=env, cwd=self.dir)
        if result.returncode != 0 or not self.mmdc.is_file():
            raise ToolchainError(f"npm ci failed in {self.dir}:\n{result.stderr.strip()}")

    def fingerprint(self) -> str:
        """The cache-key material: every version and setting that shapes output."""
        if self._fingerprint is None:
            self.ensure_installed()
            mermaid_json = self.dir / "node_modules" / "mermaid" / "package.json"
            mermaid_version = ""
            if mermaid_json.is_file():
                mermaid_version = json.loads(mermaid_json.read_text(encoding="utf-8")).get("version", "")
            browser = self.browser()
            parts = {
                "mmdc": PINNED_MERMAID_CLI,
                "mmdc-reported": _version_output([str(self.mmdc), "--version"]),
                "mermaid": mermaid_version,
                "node": _version_output(["node", "--version"]),
                "browser": _version_output([browser, "--version"]) if browser else "puppeteer-bundled",
                "config": json.dumps(MERMAID_CONFIG, sort_keys=True),
                "fonts": FONT_FAMILY,
                "background": BACKGROUND,
            }
            self._fingerprint = json.dumps(parts, sort_keys=True)
        return self._fingerprint

    def puppeteer_config(self) -> Path | None:
        """A puppeteer config pointing at the browser, written into the toolchain dir."""
        browser = self.browser()
        if browser is None:
            return None
        self.dir.mkdir(parents=True, exist_ok=True)
        config = self.dir / "puppeteer-config.json"
        config.write_text(json.dumps({"executablePath": browser, "args": ["--no-sandbox"]}), encoding="utf-8")
        return config

    def mermaid_config(self) -> Path:
        """The pinned Mermaid config, written into the toolchain dir."""
        self.dir.mkdir(parents=True, exist_ok=True)
        config = self.dir / "mermaid-config.json"
        config.write_text(json.dumps(MERMAID_CONFIG, indent=2, sort_keys=True), encoding="utf-8")
        return config


class MmdcRenderer:
    """Renders one diagram by driving the pinned ``mmdc`` binary."""

    def __init__(self, toolchain: MermaidToolchain) -> None:
        self.toolchain = toolchain

    def __call__(self, source: str, output: Path, image_format: str) -> None:
        self.toolchain.ensure_installed()
        with tempfile.TemporaryDirectory(prefix="fpdb-mermaid-") as temp:
            diagram = Path(temp) / "diagram.mmd"
            diagram.write_text(source, encoding="utf-8")
            command = [
                str(self.toolchain.mmdc),
                "-i",
                str(diagram),
                "-o",
                str(output),
                "-e",
                image_format,
                "-b",
                BACKGROUND,
                "-c",
                str(self.toolchain.mermaid_config()),
                "--no-font-embed",
                "-q",
            ]
            puppeteer = self.toolchain.puppeteer_config()
            if puppeteer is not None:
                command.extend(["-p", str(puppeteer)])
            result = _run(command)
        if result.returncode != 0 or not output.is_file():
            detail = (result.stderr or result.stdout).strip()
            raise ToolchainError(f"mmdc failed for {output.name}: {detail}")


# ---------------------------------------------------------------------------
# Staging
# ---------------------------------------------------------------------------

#: The renderer signature tests and the CLI both satisfy: diagram source, output
#: path and image format ("svg" or "png"); raises on failure.
Renderer = Callable[[str, Path, str], None]


def _image_name(fence: MermaidFence, key: str, image_format: str) -> str:
    return f"{fence.path.stem}-mermaid-{fence.index + 1}-{key[:12]}.{image_format}"


#: Markdown metacharacters that would corrupt the ``![alt](target)`` reference
#: staging writes. The reference extractors (:mod:`fpdb_3_legacy.help_manifest`
#: and :mod:`tools.check_docs_links`) match the alt text with a character class
#: that stops at the first ``]`` and do not honour backslash escapes, so a
#: quoted Mermaid label carrying link syntax would make them discover the
#: label's target instead of the rendered image. Each metacharacter is replaced
#: by a harmless lookalike, keeping the description readable and deterministic.
_ALT_TRANSLATION: Final[dict[int, str]] = str.maketrans({"[": "(", "]": ")", "\\": "/"})


def _alt_text(description: str) -> str:
    """*description* made safe to embed in a ``![alt](target)`` image reference."""
    return description.translate(_ALT_TRANSLATION)


def _cached_image(cache_dir: Path, key: str) -> tuple[str, Path] | None:
    for image_format in ("svg", "png"):
        candidate = cache_dir / f"{key}.{image_format}"
        if candidate.is_file():
            return image_format, candidate
    return None


def _render_diagram(
    fence: MermaidFence,
    key: str,
    cache_dir: Path,
    render: Renderer,
    svg_ok: Callable[[bytes], bool],
) -> tuple[str, Path]:
    """Render one fence into the cache, preferring Qt-compatible SVG."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="fpdb-diagram-") as temp:
        svg_path = Path(temp) / "diagram.svg"
        render(fence.source, svg_path, "svg")
        data = svg_path.read_bytes()
        if svg_ok(data):
            target = cache_dir / f"{key}.svg"
            target.write_bytes(data)
            return "svg", target
        png_path = Path(temp) / "diagram.png"
        render(fence.source, png_path, "png")
        target = cache_dir / f"{key}.png"
        shutil.copyfile(png_path, target)
        return "png", target


def _rewrite_fences(text: str, replacements: Iterable[tuple[MermaidFence, tuple[str, str]]]) -> str:
    """Replace each fence block with its image reference, keeping the rest."""
    lines = text.splitlines(keepends=True)
    by_start = {fence.first_line: (fence, image) for fence, image in replacements}
    out: list[str] = []
    number = 1
    while number <= len(lines):
        replacement = by_start.get(number)
        if replacement is None:
            out.append(lines[number - 1])
            number += 1
            continue
        fence, image = replacement
        ending = "\n" if lines[number - 1].endswith("\n") else ""
        out.append(f"![{image[1]}]({image[0]}){ending}")
        number = fence.last_line + 1
    return "".join(out)


def stage_diagrams(
    docs_dir: Path,
    staging_dir: Path,
    *,
    cache_dir: Path,
    fingerprint: str,
    render: Renderer,
    svg_ok: Callable[[bytes], bool] = is_qt_compatible_svg,
) -> StagingReport:
    """Copy *docs_dir* into *staging_dir* and render every Mermaid fence there.

    The authoring sources are never touched. Each fence becomes an image beside
    the staged page plus an ``![alt](image)`` line with descriptive alternative
    text whose Markdown metacharacters are neutralized, so a label cannot
    disguise a reference; ordinary code fences, links and everything else are
    preserved. Images are cached under :func:`cache_key`, so an unchanged build
    re-renders nothing; the cache directory must stay outside the docs tree.
    A fence whose renderer fails raises :class:`DiagramsError` with the source
    page and the diagram.
    """
    docs_root = Path(docs_dir).resolve()
    staging_root = Path(staging_dir).resolve()
    cache_root = Path(cache_dir).resolve()
    if staging_root == docs_root or docs_root in staging_root.parents or staging_root in docs_root.parents:
        raise DiagramsError(
            docs_root,
            "",
            "the staging directory must be separate from the docs directory (neither may contain the other)",
        )
    if cache_root == docs_root or docs_root in cache_root.parents:
        raise DiagramsError(
            docs_root,
            "",
            "the cache directory must be outside the docs directory "
            "(generated images would be written into the authoring tree and copied into staging on later runs)",
        )
    if staging_root.exists():
        shutil.rmtree(staging_root)
    shutil.copytree(docs_root, staging_root)

    report = StagingReport(staging_dir=staging_root)
    for page in sorted(staging_root.rglob("*.md")):
        relative = page.relative_to(staging_root)
        text = page.read_text(encoding="utf-8")
        fences = find_fences(text, relative)
        if not fences:
            continue
        replacements: list[tuple[MermaidFence, tuple[str, str]]] = []
        for fence in fences:
            key = cache_key(fence.source, fingerprint)
            cached = _cached_image(cache_root, key)
            cache_hit = cached is not None
            if cached is None:
                try:
                    image_format, image_path = _render_diagram(fence, key, cache_root, render, svg_ok)
                except Exception as error:
                    raise DiagramsError(docs_root / relative, fence.source, str(error)) from error
            else:
                image_format, image_path = cached
            name = _image_name(fence, key, image_format)
            shutil.copyfile(image_path, page.parent / name)
            alt = _alt_text(describe_diagram(fence))
            replacements.append((fence, (name, alt)))
            report.diagrams.append(
                StagedDiagram(fence=fence, image=name, format=image_format, alt=alt, cache_hit=cache_hit)
            )
        page.write_text(_rewrite_fences(text, replacements), encoding="utf-8")
        report.rewritten_files += 1
    return report


def check_staging(
    docs_dir: Path,
    staging_dir: Path,
    *,
    cache_dir: Path,
    fingerprint: str,
) -> list[str]:
    """Every way the staged diagrams can be missing or stale, for release.

    Returns human-readable problems; an empty list means every Mermaid fence in
    the authoring docs has a staged page, a referenced image that exists, and a
    cache entry matching the current toolchain fingerprint.
    """
    docs_root = Path(docs_dir).resolve()
    staging_root = Path(staging_dir).resolve()
    cache_root = Path(cache_dir).resolve()
    problems: list[str] = []
    for page in sorted(docs_root.rglob("*.md")):
        relative = page.relative_to(docs_root)
        text = page.read_text(encoding="utf-8")
        fences = find_fences(text, relative)
        if not fences:
            continue
        staged_page = staging_root / relative
        staged_text = staged_page.read_text(encoding="utf-8") if staged_page.is_file() else ""
        for fence in fences:
            key = cache_key(fence.source, fingerprint)
            name_svg = _image_name(fence, key, "svg")
            name_png = _image_name(fence, key, "png")
            if _cached_image(cache_root, key) is None:
                problems.append(f"{relative}: fence {fence.index + 1} has no cached render for this toolchain")
                continue
            if not staged_page.is_file():
                problems.append(f"{relative}: fence {fence.index + 1} has no staged page")
                continue
            if f"]({name_svg})" not in staged_text and f"]({name_png})" not in staged_text:
                problems.append(f"{relative}: fence {fence.index + 1} is not rewritten in the staged page (stale)")
                continue
            name = name_svg if f"]({name_svg})" in staged_text else name_png
            if not (staged_page.parent / name).is_file():
                problems.append(f"{relative}: staged image {name} is missing")
    return problems
