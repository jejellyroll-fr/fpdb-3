"""Put the pictures of the looks side by side and say what was measured (#1116)."""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from typing import Any

GAP = 12
LABEL = 30
#: What #1116 asks to see before and after: a picture of the wide dark canvas and the part of it to enlarge.
EXCERPTS = {
    "felt-alignment": ("holdem-10max--busy", (100, 180, 620, 560)),
    "just-acted-seat": ("holdem-9max-tournament--last-action", (500, 600, 280, 190)),
    "header": ("holdem-9max-tournament--last-action", (0, 0, 690, 90)),
    "long-names": ("holdem-9max-tournament--last-action", (200, 600, 370, 130)),
    "side-pots": ("plo-side-pots-10max--last-action", (320, 440, 600, 120)),
    "dense-hands": ("stud8-8max--last-action", (120, 490, 700, 270)),
}
EXCERPT_VIEW = "1280x800@1-dark"


def _load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def scene_records(out: Path) -> dict[str, dict[str, Any]]:
    """The records of each look, in the order they were drawn."""
    return {record["look"]: record for record in (_load(path) for path in sorted(out.glob("scenes-*.json")))}


def _key(shot: dict[str, Any]) -> str:
    return f"{shot['scenario']}--{shot['step']}--{shot['view']}"


def unstable(out: Path) -> list[str]:
    """The pictures that changed when the same thing was rendered again in another process."""
    again = scene_records(out / "again")
    changed = []
    for look, record in scene_records(out).items():
        if look not in again:
            continue
        second = {_key(shot): shot["pixels"] for shot in again[look]["shots"]}
        changed += [f"{look} {_key(shot)}" for shot in record["shots"] if second.get(_key(shot)) != shot["pixels"]]
    return changed


def findings(records: dict[str, dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    """Each problem once, with the pictures of each look it is on."""
    seen: dict[tuple[str, str, str], dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    for look, record in records.items():
        for shot in record["shots"]:
            for problem in shot[kind]:
                key = (shot["scenario"], problem["check"], problem["what"])
                seen[key][look].append(f"{shot['step']} {shot['view']}")
    return [
        {"scenario": scenario, "check": check, "what": what, "on": dict(where)}
        for (scenario, check, what), where in seen.items()
    ]


def sheets(out: Path, records: dict[str, dict[str, Any]], looks: tuple[str, ...]) -> int:
    """One picture per step with every look at full size, two to a row."""
    from PySide6.QtCore import QRect, Qt
    from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter

    _application = QGuiApplication.instance() or QGuiApplication([])  # text needs one
    present = [look for look in looks if look in records]
    files = {look: {_key(shot): shot for shot in records[look]["shots"]} for look in present}
    folder = out / "sheets"
    folder.mkdir(parents=True, exist_ok=True)
    for key in files[present[0]]:
        images = [(look, QImage(str(out / files[look][key]["file"]))) for look in present]
        width, height = images[0][1].width(), images[0][1].height()
        rows = (len(images) + 1) // 2
        sheet = QImage(2 * width + GAP, rows * (height + LABEL + GAP), QImage.Format.Format_RGB32)
        sheet.fill(QColor("#101418"))
        painter = QPainter(sheet)
        font = QFont("Helvetica", weight=QFont.Weight.Bold)
        font.setPixelSize(16)
        painter.setFont(font)
        painter.setPen(QColor("#f5f8fa"))
        for number, (look, image) in enumerate(images):
            x, y = (number % 2) * (width + GAP), (number // 2) * (height + LABEL + GAP)
            label = f"{look}   {key}   step {files[look][key]['frame']}"
            painter.drawText(QRect(x + 8, y, width - 8, LABEL), Qt.AlignmentFlag.AlignVCenter, label)
            painter.drawImage(x, y + LABEL, image)
        painter.end()
        if not sheet.save(str(folder / f"{key}.png"), "PNG"):
            raise OSError(f"could not write {key}.png")
    return len(files[present[0]])


def excerpts(out: Path, looks: tuple[str, ...]) -> list[str]:
    """Each part of #1116 twice its size, one look above the other, cut and never smoothed."""
    from PySide6.QtCore import QRect, Qt
    from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter

    _application = QGuiApplication.instance() or QGuiApplication([])
    (out / "excerpts").mkdir(parents=True, exist_ok=True)
    for name, (picture, (x, y, width, height)) in EXCERPTS.items():
        files = [(look, out / "scenes" / look / f"{picture}--{EXCERPT_VIEW}.png") for look in looks]
        files = [(look, file) for look, file in files if file.exists()]
        sheet = QImage(2 * width, len(files) * (2 * height + LABEL), QImage.Format.Format_RGB32)
        sheet.fill(QColor("#101418"))
        painter = QPainter(sheet)
        painter.setPen(QColor("#f5f8fa"))
        for row, (look, file) in enumerate(files):
            top = row * (2 * height + LABEL)
            painter.drawText(QRect(8, top, 2 * width - 8, LABEL), Qt.AlignmentFlag.AlignVCenter, f"{look}   {name}")
            part = QImage(str(file)).copy(x, y, width, height)
            painter.drawImage(0, top + LABEL, part.scaled(2 * width, 2 * height))
        painter.end()
        if not sheet.save(str(out / "excerpts" / f"{name}.png"), "PNG"):
            raise OSError(f"could not write {name}.png")
    return list(EXCERPTS)


def index(out: Path) -> dict[str, Any]:
    """Write ``index.json``: what each part found, ready to be read beside the pictures."""
    from tools.replayer_certification.campaign import LOOKS

    records = scene_records(out)
    geometry = {look: {_key(shot): shot["geometry"] for shot in record["shots"]} for look, record in records.items()}
    result: dict[str, Any] = {
        "looks": {look: {"origin": record["origin"], "files": record["files"]} for look, record in records.items()},
        "environment": next(iter(records.values()))["environment"] if records else {},
        "pictures": {look: len(record["shots"]) for look, record in records.items()},
        "changed when rendered again": unstable(out),
        "rendered again": bool(scene_records(out / "again")),
        "same geometry": {
            f"{one} / {other}": geometry[one] == geometry[other]
            for number, one in enumerate(geometry)
            for other in list(geometry)[number + 1 :]
        },
        "geometry": findings(records, "problems"),
        "texts": findings(records, "texts"),
        "windows": {
            path.stem: _load(path)["shots"] for path in sorted((*out.glob("desk-*.json"), *out.glob("replayer-*.json")))
        },
    }
    result["sheets"] = sheets(out, records, LOOKS) if records else 0
    result["excerpts"] = excerpts(out, LOOKS) if records else []
    (out / "index.json").write_text(json.dumps(result, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return result
