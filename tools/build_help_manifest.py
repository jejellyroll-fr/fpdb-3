#!/usr/bin/env python3
"""Stage the offline help bundle a packaged build carries (#1128).

The guides live in ``docs/`` and are authored there; a packaged build cannot
assume that directory exists, so before packaging this tool walks the dependency
graph from the five user topics, hashes every reachable file, and stages a
self-contained tree -- the manifest plus exactly the files it lists -- into
``build/help/``. The packaging then bundles that one directory:

* PyOxidizer picks it up through the ``build/help/**`` glob in
  ``pyoxidizer.bzl``'s ``make_install``;
* PyInstaller picks it up through
  ``tools/pyinstaller_hooks/hook-fpdb_3_legacy.help_manifest.py``.

The output lives in ``build/``, outside ``docs/``, which stays the single
authoring source, and is gitignored. The manifest is deterministic -- sorted
entries, sorted keys, no timestamp -- so re-running over unchanged guides
produces byte-identical output.

Usage, from the repository root, before building::

    python tools/build_help_manifest.py                      # stage into build/help
    python tools/build_help_manifest.py --output /tmp/help   # stage elsewhere
    python tools/build_help_manifest.py --check              # exit 1 if a topic is unresolvable

Runs without network access. It reads the guides and asks git for the source
revision; when git cannot answer, the manifest records no revision and the
online fallback stays on the moving branch rather than claiming a pin.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fpdb_3_legacy import help_links, help_manifest  # noqa: E402  # pylint: disable=wrong-import-position

DEFAULT_OUTPUT = ROOT / "build" / help_manifest.BUNDLE_DIRNAME


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Stage the offline help bundle (manifest + guides) for packaging.",
    )
    parser.add_argument("--docs", default=str(ROOT / "docs"), help="the authoring docs directory")
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT), help="where to stage the bundle")
    parser.add_argument("--revision", default="", help="use this source revision instead of asking git")
    parser.add_argument("--version", default="", help="use this application version instead of the package's")
    parser.add_argument(
        "--check",
        action="store_true",
        help="exit 1 when a landing topic cannot be resolved from the staged bundle",
    )
    args = parser.parse_args(argv)

    docs_dir = Path(args.docs)
    if not docs_dir.is_dir():
        print(f"No docs directory at {docs_dir}", file=sys.stderr)
        return 2

    manifest = help_manifest.build_manifest(
        docs_dir,
        help_links.TOPICS,
        version=args.version or help_manifest.application_version(),
        revision=args.revision or help_manifest.source_revision(ROOT),
    )
    output = help_manifest.stage_bundle(manifest, docs_dir, Path(args.output))

    documents = sum(1 for entry in manifest.entries if entry.kind == help_manifest.KIND_DOCUMENT)
    images = sum(1 for entry in manifest.entries if entry.kind == help_manifest.KIND_IMAGE)
    landing = sum(1 for entry in manifest.entries if entry.landing)
    print(
        f"Staged {output}: {len(manifest.entries)} file(s) "
        f"({documents} document(s), {images} image(s), {landing} landing topic(s)), "
        f"version {manifest.version or 'unknown'}, revision {manifest.revision or 'none'}."
    )

    if args.check:
        resolver = help_manifest.BundleResolver.at(output)
        problems = resolver.diagnostics()
        for problem in problems:
            print(f"  missing: {problem.render()}", file=sys.stderr)
        if problems:
            print(f"{len(problems)} resource(s) did not resolve from the staged bundle.", file=sys.stderr)
            return 1
        print("All landing topics resolve from the staged bundle.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
