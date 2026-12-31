"""Reproduce the protected iPoker cases using synthetic folders only."""

import json
import os
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fpdb_3_legacy import DetectInstalledSites as detection

ROOMS = {
    "PMU Poker": ("fr.pmu.poker.macos", "PMU PLAY"),
    "Bwin.fr Poker": ("com.entainpt.bwinpokerfr.app", "Bwin.fr Online Poker"),
    "ChampionPoker": ("com.championpoker.poker", "Championpoker Poker"),
}


def main():
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for room, (container_name, folder_name) in ROOMS.items():
            container = (
                root
                / "Library"
                / "Containers"
                / container_name
                / "Data"
                / "Library"
                / "Application Support"
                / folder_name
            )
            tables = container / "synthetic-alias" / "History" / "Data" / "Tables"
            tables.mkdir(parents=True)
            for case in ("empty", "tables_denied", "parent_denied", "file"):
                dummy = tables / "notes.txt"
                if case == "file":
                    dummy.write_text("not a hand", encoding="utf-8")
                real_listdir = os.listdir

                def listing(path, case=case, tables=tables, container=container, real_listdir=real_listdir):
                    if (case == "tables_denied" and Path(path) == tables) or (
                        case == "parent_denied" and Path(path) in (container, tables)
                    ):
                        raise PermissionError()
                    return real_listdir(path)

                config = SimpleNamespace(
                    os_family="Mac", supported_sites={room: SimpleNamespace(hero_aliases=["synthetic-alias"])}
                )
                detector = detection.iPokerDetector(config)
                detector.platform = "Darwin"
                with (
                    patch.object(Path, "home", return_value=root),
                    patch("os.listdir", side_effect=listing),
                    patch.object(detection.log, "warning") as warn,
                ):
                    result = detector._detect_skin(room)
                messages = [str(c.args[0]) % c.args[1:] if c.args[1:] else str(c.args[0]) for c in warn.call_args_list]
                rows.append(
                    dict(
                        room=room,
                        case=case,
                        detected=result["detected"],
                        denied=bool(result.get("listing_denied")),
                        has_hands=result.get("has_hands"),
                        listing_status=result.get("listing_status"),
                        warnings=len(messages),
                        alias_in_warning=any("synthetic-alias" in m for m in messages),
                        path_in_warning=any(str(root) in m for m in messages),
                    )
                )
    print(json.dumps(rows, indent=2))


if __name__ == "__main__":
    main()
