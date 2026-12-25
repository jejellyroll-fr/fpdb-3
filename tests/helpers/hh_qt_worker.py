"""Synthetic fault injection around the real worker protocol for Qt tests.

The worker, JSON Lines transport and QProcess are real. Double modes substitute
only the engine/packager; real modes run the unmodified business engine.
Control files are test-only, under a private temporary directory.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

from fpdb_3_legacy.hh_batch import worker
from tests.helpers import hh_isolation_double as double


def _signal(name: str, value: object) -> None:
    double._signal(name, value)


def _held_parse(path, _progress, _should_cancel):
    if os.environ.get("HH_QT_MODE") == "double-fail":
        _fault_parse(path, collision=False)
    else:
        double._parse_behind_a_barrier(path)


def _fault_parse(path, *, collision: bool):
    """Inject a fault at the first seat in a real converter instance."""
    import tempfile

    from fpdb_3_legacy import anonymize_hh
    from fpdb_3_legacy.Hand import Hand
    from fpdb_3_legacy.PokerStarsToFpdb import PokerStars

    original = Hand.addPlayer

    def converter(**kwargs):
        observe = kwargs["seat_observer"]
        entered = False

        def conflict(token, seat, name, chips, position, sitout):
            nonlocal entered
            observe(token, seat, name, chips, position, sitout)
            if not entered and seat is not None:
                entered = True
                _signal("collision" if collision else "collecting", Hand.addPlayer is original)
                double._wait_for("go")
                if collision:
                    observe(token, seat, "OtherSyntheticIdentity", chips, position, sitout)
                else:
                    raise RuntimeError(f"{path}: {double.MARKER}")

        return PokerStars(**{**kwargs, "seat_observer": conflict})

    with tempfile.TemporaryDirectory() as folder:
        try:
            anonymize_hh._parse(converter, anonymize_hh._temp_config(Path(folder)), path)
        except ValueError:
            if collision:
                _signal("collision_detected", True)
            raise


def _colliding_parse(path, _progress, _should_cancel):
    _fault_parse(path, collision=True)


def _real_seat_gate(*, fail: bool = False) -> None:
    """Observe a real converter instance without replacing any Hand methods."""
    from fpdb_3_legacy import parser_registry
    from fpdb_3_legacy.Hand import Hand
    from fpdb_3_legacy.PokerStarsToFpdb import PokerStars

    original = Hand.addPlayer
    get_parser = parser_registry.get_parser_class
    entered = False

    def gated_parser(room):
        if room != "PokerStars":
            return get_parser(room)

        class Gated(PokerStars):  # pylint: disable=abstract-method  # inherited concrete parser methods
            def __init__(self, **kwargs):
                previous = kwargs.get("seat_observer")

                def observe(*event):
                    nonlocal entered
                    if not entered:
                        entered = True
                        _signal("collecting", Hand.addPlayer is original)
                        double._wait_for("go")
                        if fail:
                            raise RuntimeError(f"Synthetic parser failure: {double.MARKER}")
                    if previous is not None:
                        previous(*event)

                super().__init__(**{**kwargs, "seat_observer": observe})

        return Gated

    parser_registry.get_parser_class = gated_parser


def _real_phase_gate(phase: str) -> None:
    """Pause the real engine at a reported phase or just after staging a file."""
    from fpdb_3_legacy.hh_batch import engine

    def gate():
        _signal("phase", phase)
        double._wait_for("go")

    if phase == "inventory":
        collect = engine.inventory.collect_inputs

        def held_collect(*args, **kwargs):
            result = collect(*args, **kwargs)
            gate()
            return result

        setattr(engine.inventory, "collect_inputs", held_collect)
    elif phase == "staging":
        accept = engine._accept

        def held_accept(*args, **kwargs):
            accept(*args, **kwargs)
            gate()

        setattr(engine, "_accept", held_accept)
    else:
        build = engine.build_preview

        def held_build(*args, **kwargs):
            progress = kwargs["progress"]
            entered = False

            def observe(event):
                nonlocal entered
                progress(event)
                if event.stage == phase and not entered:
                    entered = True
                    gate()

            return build(*args, **{**kwargs, "progress": observe})

        setattr(engine, "build_preview", held_build)


def _real_reparse_gate() -> None:
    """Pause inside the actual output converter, without changing Hand."""
    from fpdb_3_legacy import parser_registry
    from fpdb_3_legacy.Hand import Hand
    from fpdb_3_legacy.PokerStarsToFpdb import PokerStars

    original = Hand.addPlayer
    get_parser = parser_registry.get_parser_class

    class Gated(PokerStars):  # pylint: disable=abstract-method  # inherited concrete parser methods
        def __init__(self, **kwargs):
            previous = kwargs.get("seat_observer")
            output = str(kwargs["in_path"]).endswith("-copy.txt")
            entered = False

            def observe(*event):
                nonlocal entered
                if output and not entered:
                    entered = True
                    _signal("reparsing", Hand.addPlayer is original)
                    double._wait_for("go")
                if previous is not None:
                    previous(*event)

            super().__init__(**{**kwargs, "seat_observer": observe})

    parser_registry.get_parser_class = lambda room: Gated if room == "PokerStars" else get_parser(room)


def _configure_double(mode: str) -> None:
    double._BEHAVIOURS["qt-hold"] = _held_parse
    double._BEHAVIOURS["qt-collision"] = _colliding_parse
    behaviours = {
        "double-hold": "qt-hold",
        "double-fail": "qt-hold",
        "double-collision": "qt-collision",
        "double-leak": "leak-then-succeed",
        "double-write": "write-barrier",
    }
    os.environ["HH_DOUBLE"] = behaviours.get(mode, "ok")
    if mode == "double-phase":
        phase = os.environ["HH_QT_PHASE"]

        def gated_build(_paths, _options, staging_dir, *, progress, should_cancel):
            # Exercise cancellation at deterministic boundaries of the double.
            progress(double.contracts.Progress(phase, 0, 1))
            if phase == "staging":
                target = staging_dir / "out" / "partial.txt"
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("synthetic partial", encoding="utf-8")
            _signal("phase", phase)
            deadline = time.monotonic() + 60
            while not should_cancel():
                if time.monotonic() > deadline:
                    raise TimeoutError(phase)
                time.sleep(0.01)
            raise double.contracts.BatchError("inventory.cancelled")

        gated_build.__name__ = "build_preview"
        setattr(double, "build_preview", gated_build)


def main() -> int:
    mode = os.environ.get("HH_QT_MODE", "real")
    run = worker._run

    def traced_run(*args, **kwargs):
        _signal(
            "worker",
            {
                "pid": os.getpid(),
                "cwd": os.getcwd(),
                "data": os.environ.get("FPDB_DATA_DIR"),
            },
        )
        if mode in {"real-seat", "real-fail"}:
            _real_seat_gate(fail=mode == "real-fail")
        elif mode == "real-phase":
            _real_phase_gate(os.environ["HH_QT_PHASE"])
        elif mode == "real-reparse":
            _real_reparse_gate()
        return run(*args, **kwargs)

    worker._run = traced_run
    if mode.startswith("double"):
        _configure_double(mode)
        return double.main()
    return worker.main()


if __name__ == "__main__":
    raise SystemExit(main())
