"""Command line of the replayer certification (#1116)."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from pathlib import Path

#: The looks every campaign has, and the names that are not a folder's.
RESERVED_NAMES = ("built-in", "synthetic", ".", "..")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m tools.replayer_certification", description=__doc__)
    parser.add_argument("--root", type=Path, required=True, help="the throwaway workspace, outside the repository")
    parser.add_argument("--out", type=Path, required=True, help="where the pictures and measures go, outside it too")
    commands = parser.add_subparsers(dest="command", required=True)
    everything = commands.add_parser("all", help="build the workspace and run the whole campaign")
    everything.add_argument(
        "--skin",
        action="append",
        default=[],
        metavar="NAME=REVISION:PATH",
        help="a skin of the repository's history to compare; repeat for each, the one to certify last",
    )
    everything.add_argument("--once", action="store_true", help="do not render everything a second time")
    everything.add_argument("--no-windows", action="store_true", help="only the offscreen tables")
    commands.add_parser("index", help="assemble the sheets and the index again from what is in --out")
    commands.add_parser("scenes", help="one look (used by 'all')").add_argument("look")
    for name in ("replayers", "desk"):
        part = commands.add_parser(name, help="one palette and language (used by 'all')")
        part.add_argument("palette", choices=("dark", "light"))
        part.add_argument("language")
    return parser


def _skins(values: Sequence[str]) -> dict[str, tuple[str, str]]:
    skins = {}
    for value in values:
        name, named, place = value.partition("=")
        revision, located, path = place.partition(":")
        if not (named and located and name and revision and path) or "/" in name:
            raise ValueError(f"--skin expects NAME=REVISION:PATH, not {value!r}")
        if name in RESERVED_NAMES or name in skins:
            raise ValueError(f"--skin needs a name of its own, not {name!r}")
        skins[name] = (revision, path)
    return skins


def main(argv: Sequence[str] | None = None) -> int:
    """Run one part or all of them; nothing is written inside the repository."""
    from tools.replayer_certification import campaign

    arguments = _parser().parse_args(argv)
    root, out = arguments.root.resolve(), arguments.out.resolve()
    for folder in (root, out):
        if folder.is_relative_to(campaign.REPO):
            print(f"{folder.name} is inside the repository: pictures stay out of it", file=sys.stderr)
            return 2
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    if arguments.command == "all":
        try:
            skins = _skins(arguments.skin)
        except ValueError as error:
            print(error, file=sys.stderr)
            return 2
        campaign.prepare(root, skins)
        found = campaign.run_all(root, out, twice=not arguments.once, windows=not arguments.no_windows)
        print(f"{sum(found['pictures'].values())} tables, {found['sheets']} sheets, see {out / 'index.json'}")
        return 0
    if arguments.command == "index":
        from tools.replayer_certification.report import index

        index(out)
        return 0
    if arguments.command == "scenes":
        campaign.run_scenes(root, arguments.look, out)
    elif arguments.command == "desk":
        campaign.run_desk(root, arguments.palette, arguments.language, out)
    else:
        campaign.run_replayers(root, arguments.palette, arguments.language, out)
    sys.stdout.flush()
    # The windows leave worker threads behind; everything is written by now.
    os._exit(0)


if __name__ == "__main__":
    sys.exit(main())
