#!/usr/bin/env python3
"""Render the guides' Mermaid fences into local images, in a staging tree (#1131).

The guides in ``docs/`` are the single authoring source and are never
modified. This tool copies them into a staging directory, renders every fenced
Mermaid block there to a local image -- Qt-compatible SVG when the SVG avoids
browser-only features, PNG otherwise -- and rewrites the fence into an
``![alt](image)`` reference with descriptive alternative text. Rendered images
are cached under a key of the diagram source and the toolchain fingerprint
(CLI, Mermaid, Node and browser versions, Mermaid config and fonts), so an
unchanged build re-renders nothing.

The pinned Mermaid CLI is installed on demand with ``npm ci`` from the
committed lockfile in ``tools/mermaid/`` into a gitignored toolchain directory.
Nothing is downloaded at player time and no Node.js or browser is needed to
read the guides.

Run the existing manifest build against the staging tree afterwards::

    python tools/build_help_diagrams.py
    python tools/build_help_manifest.py --docs build/help-staging

Usage, from the repository root::

    python tools/build_help_diagrams.py                 # stage into build/help-staging
    python tools/build_help_diagrams.py --check          # exit 1 on missing or stale outputs
    python tools/build_help_diagrams.py --staging /tmp/s # stage elsewhere

The browser is discovered from ``FPDB_MERMAID_BROWSER`` or
``PUPPETEER_EXECUTABLE_PATH``, then common install locations; with none found,
puppeteer's own pinned Chromium is downloaded on first use. Ordinary Python
jobs never invoke any of this -- the tests inject a renderer.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fpdb_3_legacy import help_diagrams  # noqa: E402  # pylint: disable=wrong-import-position


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Render the guides' Mermaid fences into local images in a staging tree.",
    )
    parser.add_argument("--docs", default=str(ROOT / "docs"), help="the authoring docs directory")
    parser.add_argument(
        "--staging", default=str(ROOT / help_diagrams.DEFAULT_STAGING_DIR), help="where to stage the transformed tree"
    )
    parser.add_argument(
        "--cache", default=str(ROOT / help_diagrams.DEFAULT_CACHE_DIR), help="the render cache directory"
    )
    parser.add_argument(
        "--toolchain",
        default=str(ROOT / help_diagrams.DEFAULT_TOOLCHAIN_DIR),
        help="where the pinned Mermaid CLI is installed on demand",
    )
    parser.add_argument("--browser", default="", help="the browser executable to drive (else auto-detected)")
    parser.add_argument(
        "--check",
        action="store_true",
        help="exit 1 when a fence in docs/ has a missing or stale staged output",
    )
    args = parser.parse_args(argv)

    docs_dir = Path(args.docs)
    if not docs_dir.is_dir():
        print(f"No docs directory at {docs_dir}", file=sys.stderr)
        return 2

    toolchain = help_diagrams.MermaidToolchain(
        Path(args.toolchain),
        manifest_dir=ROOT / help_diagrams.TOOLCHAIN_MANIFEST_DIR,
        browser=args.browser or None,
    )
    try:
        fingerprint = toolchain.fingerprint()
    except help_diagrams.ToolchainError as error:
        print(f"Mermaid toolchain unavailable: {error}", file=sys.stderr)
        return 2

    if args.check:
        problems = help_diagrams.check_staging(
            docs_dir,
            Path(args.staging),
            cache_dir=Path(args.cache),
            fingerprint=fingerprint,
        )
        for problem in problems:
            print(f"  stale: {problem}", file=sys.stderr)
        if problems:
            print(
                f"{len(problems)} diagram(s) are missing or stale; run tools/build_help_diagrams.py.", file=sys.stderr
            )
            return 1
        print("Every Mermaid fence has a fresh staged output.")
        return 0

    try:
        report = help_diagrams.stage_diagrams(
            docs_dir,
            Path(args.staging),
            cache_dir=Path(args.cache),
            fingerprint=fingerprint,
            render=help_diagrams.MmdcRenderer(toolchain),
        )
    except help_diagrams.DiagramsError as error:
        print(str(error), file=sys.stderr)
        return 1

    formats = {f: sum(1 for diagram in report.diagrams if diagram.format == f) for f in ("svg", "png")}
    print(
        f"Staged {report.staging_dir}: {len(report.diagrams)} diagram(s) in {report.rewritten_files} file(s) "
        f"({formats['svg']} svg, {formats['png']} png; {report.rendered} rendered, {report.cache_hits} cache hits)."
    )
    print(f"Next: python tools/build_help_manifest.py --docs {report.staging_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
