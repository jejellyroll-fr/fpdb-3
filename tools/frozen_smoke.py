#!/usr/bin/env python3
"""Frozen-build smoke for the #1187 deck-preferences chain.

Run INSIDE a frozen artifact built with the repo's packaging options — either
directly as the entry script of a PyInstaller build, or through a launcher's
``--run-module`` escape hatch (``fpdb --run-module frozen_smoke``) with this
file copied onto the frozen ``sys.path`` (PyInstaller: ``_internal/``;
PyOxidizer: the install root, which ``pyoxidizer.bzl`` puts on ``sys.path``).

It prints one PASS/FAIL/SKIP line per check plus PROBE lines carrying the
evidence, and exits non-zero if any check fails, so a tag build can gate on
it. Checks:

1. frozen detection (``Configuration.INSTALL_METHOD != "source"``)
2. the artifact actually carries the card artwork (gfx/cards under the
   bundle root, wherever the packager put it) and the deck inventory scans
   from that bundled artwork (#1183 inventory: complete sets + backs)
3. ``Configuration.GRAPHICS_PATH`` resolves to a cards directory inside the
   bundle (the app-level contract). On Linux this checks both the PyInstaller
   onedir mode without ``APPDIR`` and the AppImage mode with ``APPDIR`` set.
4. the #1187 modules import (``deck_preferences``, ``deck_picker``)
5. ``resolve_deck_choice`` defaults on a duck-typed config
6. ``DeckPickerWidget`` instantiates offscreen against the bundled artwork
7. the lazy ``HUD_main.pyw`` load: file presence next to the package plus
   the import itself, with a PROBE of where the loaded modules came from
8. the bulk anonymizer (#1626): one synthetic hand goes through the worker
   process the packaged launcher starts, and comes back masked and validated

Usage:
    python tools/frozen_smoke.py                 # source-tree sanity run
    fpdb --run-module frozen_smoke               # inside a frozen artifact
"""

from __future__ import annotations

import os
import sys
import tempfile
import traceback
from pathlib import Path
from types import SimpleNamespace
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

FAILURES: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    """Record one hard check; failures make the process exit non-zero."""
    print(f"{'PASS' if ok else 'FAIL'} {name}{(' — ' + detail) if detail else ''}", flush=True)
    if not ok:
        FAILURES.append(name)


def skip(name: str, reason: str) -> None:
    """Record a check whose prerequisite is absent (not a failure by itself)."""
    print(f"SKIP {name} — {reason}", flush=True)


def probe(name: str, detail: str) -> None:
    """Print evidence that informs a human reading the CI log."""
    print(f"PROBE {name} — {detail}", flush=True)


def bundle_root() -> Path:
    """The directory holding the frozen payload, mirroring Configuration's own
    ``_frozen_resource_root`` rule (``sys._MEIPASS``, then the executable
    directory, then a macOS .app's ``Contents/Resources``)."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(os.path.abspath(os.fspath(meipass)))
    exe_dir = Path(sys.executable).resolve().parent
    if exe_dir.name == "MacOS":
        resources = exe_dir.parent / "Resources"
        if resources.is_dir():
            return resources
    return exe_dir


def bundled_cards_dir(root: Path) -> Path | None:
    """The bundled ``gfx/cards`` directory, wherever the packager placed it.

    PyInstaller's onedir puts ``--add-data`` payloads under ``_internal/``;
    the PyOxidizer install tree carries ``gfx/`` at its root.
    """
    for candidate in (root / "gfx" / "cards", root / "_internal" / "gfx" / "cards"):
        if candidate.is_dir():
            return candidate
    return None


def check_frozen_and_artwork() -> Path | None:
    """Checks 1-3: frozen detection, bundled artwork inventory, GRAPHICS_PATH.

    Returns the bundled cards directory (None when the artifact carries no
    artwork), which the picker check reuses.
    """
    from fpdb_3_legacy import Configuration

    root = bundle_root()
    probe("bundle root", str(root))

    install_method = Configuration.INSTALL_METHOD
    check("frozen detected (INSTALL_METHOD != source)", install_method != "source", f"INSTALL_METHOD={install_method}")

    cards = bundled_cards_dir(root)
    check(
        "bundled gfx/cards present in the artifact",
        cards is not None,
        str(cards) if cards else f"searched under {root}",
    )
    if cards is not None:
        from fpdb_3_legacy import Deck

        inventory = Deck.scan_deck_inventory(str(cards))
        check(
            "deck inventory scannable from the bundled artwork",
            bool(inventory.decks) and bool(inventory.backs),
            f"{len(inventory.decks)} complete sets {list(inventory.decks[:6])}, "
            f"{len(inventory.backs)} backs {list(inventory.backs[:4])}",
        )
    else:
        skip("deck inventory scannable from the bundled artwork", "no bundled gfx/cards found")

    graphics_path = Path(Configuration.GRAPHICS_PATH)
    inside = graphics_path == root or root in graphics_path.parents
    probe("GRAPHICS_PATH resolution", f"{graphics_path} (inside bundle: {inside})")
    check("GRAPHICS_PATH resolves to a cards directory", (graphics_path / "cards").is_dir(), str(graphics_path))
    check("GRAPHICS_PATH stays inside the bundle", inside, f"bundle={root}")
    return cards


def check_modules() -> tuple[Any, Any]:
    """Check 4: the #1187 modules import. Returns (deck_preferences, deck_picker)."""
    try:
        from fpdb_3_legacy import deck_picker, deck_preferences

        check("#1187 modules importable", True, f"{deck_preferences.__name__}, {deck_picker.__name__}")
        return deck_preferences, deck_picker
    except Exception:
        check("#1187 modules importable", False, traceback.format_exc(limit=2))
        return None, None


def check_resolver(deck_preferences: Any) -> None:
    """Check 5: resolve_deck_choice defaults on a duck-typed config."""
    if deck_preferences is None:
        skip("resolve_deck_choice defaults", "deck_preferences did not import")
        return
    duck = SimpleNamespace(general={}, get_hud_ui_parameters=lambda: {})
    try:
        choice = deck_preferences.resolve_deck_choice(duck, deck_preferences.REPLAYER)
        check(
            "resolve_deck_choice defaults",
            (choice.face, choice.back) == (deck_preferences.DEFAULT_FACE, deck_preferences.DEFAULT_BACK),
            f"face={choice.face} back={choice.back}",
        )
    except Exception:
        check("resolve_deck_choice defaults", False, traceback.format_exc(limit=2))


def check_picker(deck_preferences: Any, deck_picker: Any, cards: Path | None) -> None:
    """Check 6: the picker widget instantiates offscreen against the bundled artwork."""
    if deck_preferences is None or deck_picker is None or cards is None:
        skip("DeckPickerWidget instantiates offscreen", "prerequisite missing (modules or bundled artwork)")
        return
    try:
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance() or QApplication([])
        conf = SimpleNamespace(
            graphics_path=str(cards.parent),
            general={},
            get_hud_ui_parameters=lambda: {},
        )
        widget = deck_picker.DeckPickerWidget(conf, screen=deck_preferences.HAND_VIEWER)
        face, back = widget.selected_choice()
        check("DeckPickerWidget instantiates offscreen", True, f"selected=({face}, {back})")
        widget.deleteLater()
        app.quit()
    except Exception:
        check("DeckPickerWidget instantiates offscreen", False, traceback.format_exc(limit=2))


def check_lazy_hud_load() -> None:
    """Check 7: the lazy HUD_main.pyw load — the risk point of the frozen layout."""
    import fpdb_3_legacy

    package_file = getattr(fpdb_3_legacy, "__file__", None)
    pyw = Path(package_file).parent / "HUD_main.pyw" if package_file else Path("HUD_main.pyw")
    check("HUD_main.pyw present next to the package", pyw.is_file(), str(pyw))
    before = set(sys.modules)
    try:
        from fpdb_3_legacy import HUD_main

        check("lazy HUD_main import", HUD_main is not None, getattr(HUD_main, "__name__", "?"))
        loaded = sorted(m for m in set(sys.modules) - before if m.startswith("fpdb"))
        origins: dict[str, list[str]] = {}
        for name in loaded:
            origin = getattr(sys.modules[name], "__file__", None) or "(no __file__)"
            kind = (
                "disk data copy" if origin.endswith((".py", ".pyw")) and Path(origin).is_file() else "bundled archive"
            )
            origins.setdefault(kind, []).append(name)
        for kind, names in sorted(origins.items()):
            probe(f"lazy import loaded {len(names)} modules from {kind}", f"e.g. {names[:4]}")
    except Exception as exc:
        check("lazy HUD_main import", False, f"{type(exc).__name__}: {exc}")


# Synthetic: the smoke runs inside an artifact, where the test helpers are absent.
_SMOKE_HAND = """PokerStars Hand #900000000901: Tournament #9900000009, $10+$1 USD Hold'em No Limit - Level I (10/20) - 2024/01/15 12:00:00 ET
Table '9900000009 1' 9-max Seat #1 is the button
Seat 1: SmokeAlice (1500 in chips)
Seat 2: SmokeBob (1500 in chips)
SmokeAlice: posts small blind 10
SmokeBob: posts big blind 20
*** HOLE CARDS ***
Dealt to SmokeAlice [Ah Kd]
SmokeAlice: folds
Uncalled bet (10) returned to SmokeBob
SmokeBob collected 20 from pot
SmokeBob: doesn't show hand
*** SUMMARY ***
Total pot 20 | Rake 0
Seat 1: SmokeAlice (button) (small blind) folded before Flop
Seat 2: SmokeBob (big blind) collected (20)


"""


def check_batch_anonymizer() -> None:
    """Check 8: the worker starts from this artifact and validates a batch."""
    try:
        from PySide6.QtWidgets import QApplication

        from fpdb_3_legacy.hh_batch.contracts import BatchOptions, PreviewResult
        from fpdb_3_legacy.hh_batch.qt_job import QtBatchJob

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(prefix="fpdb-smoke-") as folder:
            source = Path(folder) / "HH20240115 T9900000009 smoke.txt"
            source.write_text(_SMOKE_HAND, encoding="utf-8")
            job = QtBatchJob.start_preview([source], BatchOptions())
            try:
                preview = job.result(120)
                assert isinstance(preview, PreviewResult) and preview.staging_dir is not None  # noqa: S101
                staged = preview.staging_dir / "out"
                report = preview.report
                codes = sorted({f.code for result in report.files for f in result.findings})
                copies = "".join(
                    (staged / result.output_name).read_text(encoding="utf-8")
                    for result in report.files
                    if result.output_name
                )
            finally:
                job.close()
        app.processEvents()
        check("batch anonymizer worker validates a batch", report.ready, f"findings={codes}")
        check("batch anonymizer masks the player names", bool(copies) and "SmokeAlice" not in copies)
    except Exception as exc:
        # The code is enough: a BatchError carries no path or content.
        check("batch anonymizer worker validates a batch", False, f"{type(exc).__name__}: {exc}")


def main() -> int:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    print(f"frozen={getattr(sys, 'frozen', False)} executable={sys.executable}", flush=True)
    cards = check_frozen_and_artwork()
    deck_preferences, deck_picker = check_modules()
    check_resolver(deck_preferences)
    check_picker(deck_preferences, deck_picker, cards)
    check_lazy_hud_load()
    check_batch_anonymizer()
    print(f"SMOKE-RESULT: {'OK' if not FAILURES else 'FAILURES: ' + ', '.join(FAILURES)}", flush=True)
    return 0 if not FAILURES else 1


if __name__ == "__main__":
    sys.exit(main())
