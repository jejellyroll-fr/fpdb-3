"""Run the certification: every hand with every look, then the real windows (#1116).

Each look is rendered in a process of its own, so nothing cached for one can show on
another, and the whole set can be rendered twice to prove that a difference between two
pictures comes from the artwork. Pictures and measures go to the folder the caller names
and nowhere else.
"""

from __future__ import annotations

import json
import subprocess  # nosec B404  # fixed argument vectors, never a shell
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from tools.replayer_certification import hands, workspace

REPO = Path(__file__).resolve().parents[2]
#: The canvas of a 1800 x 1080 window less its inspector and controls, in round figures.
WIDE_CANVAS = (1280, 800)
#: The canvas of the replayer's smallest window, 900 x 620, its inspector open.
SMALL_CANVAS = (560, 426)
THEMES = {"dark": "dark_teal.xml", "light": "light_blue.xml"}
#: The windows are opened once per palette and language that can change them.
WINDOW_RUNS = (("dark", "en"), ("light", "en"), ("dark", "fr_FR"))
PROCESSES = 4


def _save(image: Any, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not image.save(str(path), "PNG"):
        raise OSError(f"could not write {path.name}")


def _write(path: Path, record: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


# -- one process -------------------------------------------------------------------------------------------------


def run_scenes(root: Path, look_name: str, out: Path) -> None:
    """Every scenario with one look: the steps on the wide canvas, the last action on the others."""
    workspace.isolate(root)
    from PySide6.QtWidgets import QApplication

    from tools.replayer_certification import scenes

    app = QApplication.instance() or QApplication([])
    look = _look(root, look_name)
    views = [
        (scenes.View(*WIDE_CANVAS), hands.STEPS),
        (scenes.View(*SMALL_CANVAS, theme=THEMES["light"]), (hands.LAST_ACTION,)),
        (scenes.View(*WIDE_CANVAS, dpr=2.0, theme=THEMES["light"]), (hands.LAST_ACTION,)),
    ]
    store = workspace.Hands(root)
    records = []
    for name, scenario in hands.SCENARIOS.items():
        hand = store.load(scenario)
        for view, steps in views:
            for step in steps:
                shot = scenes.render(hand, scenario, step, look, view)
                file = f"{name}--{step}--{view.label}.png"
                _save(shot.image, out / "scenes" / look_name / file)
                records.append(
                    {
                        "scenario": name,
                        "step": step,
                        "view": view.label,
                        "frame": f"{shot.frame_index + 1}/{shot.frame_count}",
                        "file": f"scenes/{look_name}/{file}",
                        "pixels": shot.pixels,
                        "geometry": shot.geometry,
                        "problems": shot.problems,
                        "texts": shot.faint,
                    }
                )
    store.close()
    from tools.replayer_certification.windows import environment

    order = look_names(root).index(look_name)
    record = {
        "look": look_name,
        "order": order,
        "origin": look.origin,
        "files": look.files,
        "environment": environment(),
    }
    _write(out / f"scenes-{look_name}.json", record | {"shots": records})
    app.processEvents()


def look_names(root: Path) -> list[str]:
    """The looks that were prepared: the built-in table, the synthetic skin, then the ones asked for."""
    return list(json.loads((root / "looks.json").read_text(encoding="utf-8")))


def window_looks(names: list[str], *, everything: bool) -> list[str]:
    """The looks the windows are opened with: the skin being certified is the last one asked for."""
    chosen = [*names[:2], names[-1]] if everything else [names[0], names[-1]]
    return list(dict.fromkeys(chosen))


def _look(root: Path, name: str) -> Any:
    from tools.replayer_certification.skins import Look

    record = json.loads((root / "looks.json").read_text(encoding="utf-8"))[name]
    return Look(name, Path(record["folder"]) if record["folder"] else None, record["origin"], record["files"])


def run_replayers(root: Path, palette: str, language: str, out: Path) -> None:
    """The real replayer: HUD on and off, inspector open and folded, half a screen and the smallest window."""
    workspace.isolate(root)
    from PySide6.QtWidgets import QApplication

    from tools.replayer_certification import windows

    _application = QApplication.instance() or QApplication([])
    run = f"replayer-{palette}-{language}"
    looks = window_looks(look_names(root), everything=palette == "dark" and language == "en")
    cases: list[tuple[str, str, tuple[int, int], bool, bool]] = []
    for hud in (False, True):
        cases += [(f"hud-{'on' if hud else 'off'}", "hud", windows.WIDE, hud, True)]
    cases += [
        ("hud-on-folded", "hud", windows.WIDE, True, False),
        ("hud-on-half", "hud", windows.HALF_SCREEN, True, True),
    ]
    cases += [
        ("ten-seats-smallest", "holdem-10max", windows.SMALLEST, False, True),
        ("ten-seats-smallest-folded", "holdem-10max", windows.SMALLEST, False, False),
        ("side-pots-half", "plo-side-pots-10max", windows.HALF_SCREEN, False, True),
        ("stud-half", "stud8-8max", windows.HALF_SCREEN, False, True),
        ("long-names-half", "holdem-9max-tournament", windows.HALF_SCREEN, False, True),
    ]
    replayers = windows.Replayers(windows.private_copy(root, run), THEMES[palette], language)
    records = []
    for look_name in looks:
        for case, scenario, size, hud, inspector in cases:
            image, measured = replayers.shot(scenario, _look(root, look_name), size, hud=hud, inspector=inspector)
            file = f"windows/{run}/{case}--{look_name}.png"
            _save(image, out / file)
            records.append({"case": case, "look": look_name, "file": file} | measured)
    replayers.close()
    _write(out / f"{run}.json", {"run": run, "environment": windows.environment(), "shots": records})


def run_desk(root: Path, palette: str, language: str, out: Path) -> None:
    """The Tournament Viewer and its replayer on one tournament, across its changes of game."""
    workspace.isolate(root)
    from PySide6.QtWidgets import QApplication

    from tools.replayer_certification import scenes, windows

    _application = QApplication.instance() or QApplication([])
    run = f"desk-{palette}-{language}"
    desk = windows.Desk(windows.private_copy(root, run), THEMES[palette], language)
    half = windows.HALF_SCREEN
    records = []

    def keep(case: str, image: Any, **more: Any) -> Any:
        file = f"windows/{run}/{case}.png"
        _save(image, out / file)
        records.append({"case": case, "file": file} | more | desk.state())
        return image

    desk.open_hand(8012)
    desk.show_step()
    keep("1-razz", desk.pair(half, half))
    desk.replayer.next_hand_clicked()
    keep("2-stud-start", desk.pair(half, half))
    desk.show_step()
    keep("3-stud", desk.pair(half, half))
    for _hand in range(4):
        desk.replayer.next_hand_clicked()
    desk.show_step()
    before = keep("4-stud8", desk.pair(half, half))
    desk.pair((1920, 1040), (1800, 1040))
    after = desk.pair(half, half)
    keep("5-stud8-back-from-wide", after, changed_pixels=scenes.difference(before, after))
    desk.collapse_filters(True)
    keep("6-filters-collapsed", desk.pair(half, half))
    keep("7-replayer-left", desk.pair(half, half, viewer_left=False))
    _write(out / f"{run}.json", {"run": run, "environment": windows.environment(), "shots": records})


# -- all of them -------------------------------------------------------------------------------------------------


def prepare(root: Path, looks: dict[str, tuple[str, str]]) -> None:
    """The workspace, and each look in a folder of its own. ``looks`` gives a revision and a path for each git one."""
    workspace.isolate(root)
    from tools.replayer_certification import skins

    counts = workspace.build(root)
    folder = root / "skins"
    found = {skins.BUILTIN: skins.Look(skins.BUILTIN), skins.SYNTHETIC: skins.synthetic(folder)}
    for name, (revision, tree) in looks.items():
        found[name] = skins.from_git(REPO, name, revision, tree, folder)
    _write(
        root / "looks.json",
        {
            name: {"folder": str(look.folder) if look.folder else "", "origin": look.origin, "files": look.files}
            for name, look in found.items()
        },
    )
    _write(root / "workspace.json", counts)


def _child(root: Path, out: Path, *arguments: str) -> None:
    """One part of the campaign in its own process; its words are kept beside its pictures."""
    log = out / "logs" / f"{'-'.join(arguments)}.txt"
    log.parent.mkdir(parents=True, exist_ok=True)
    command = (sys.executable, "-m", "tools.replayer_certification", "--root", str(root), "--out", str(out), *arguments)
    with log.open("w", encoding="utf-8") as stream:
        done = subprocess.run(  # nosec B603  # nosemgrep  # this interpreter, fixed argv, no shell
            command, cwd=REPO, stdout=stream, stderr=subprocess.STDOUT, check=False, timeout=1800
        )
    if done.returncode:
        raise RuntimeError(f"{' '.join(arguments)} failed, see {log}")


def forget_results(out: Path) -> None:
    """Drop the measures of an earlier run in the same folder, or the index would mix the two."""
    for folder in (out, out / "again"):
        for pattern in ("scenes-*.json", "desk-*.json", "replayer-*.json"):
            for old in folder.glob(pattern):
                old.unlink()


def run_all(root: Path, out: Path, *, twice: bool = True, windows: bool = True) -> dict[str, Any]:
    """Every part, a few at a time, and the index of what they found."""
    names = look_names(root)
    forget_results(out)
    jobs = [(out, "scenes", name) for name in names]
    if twice:
        jobs += [(out / "again", "scenes", name) for name in reversed(names)]
    if windows:
        jobs += [(out, kind, *run) for kind in ("desk", "replayers") for run in WINDOW_RUNS]
    with ThreadPoolExecutor(PROCESSES) as pool:
        for done in [pool.submit(_child, root, where, *arguments) for where, *arguments in jobs]:
            done.result()
    from tools.replayer_certification.report import index

    return index(out)
