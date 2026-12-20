"""What to fix in a replayer skin folder, layer by layer (#1352).

The replayer skips a layer it cannot use and paints its own instead, which is right
for a user and useless to the artist: nothing says which file was refused, or why a
valid one looks different from Inkscape. This module answers that. It reads the
folder with the replayer's own layer names, metadata and Qt renderer, and never
writes to it.

Three kinds of finding, because they call for different reactions:

* ``ERROR``: the replayer cannot use the file, or part of it draws nothing;
* ``WARNING``: the file is used, and Qt draws it differently from a browser or Inkscape,
  or it will not line up with the table;
* ``NOTE``: worth knowing, nothing to repair.

A missing layer is none of these: every layer is optional.

What is said of Qt here was measured with the project's PySide6, not read in a table
of SVG support: ``clip-path`` and ``mix-blend-mode`` are ignored, ``mask`` and a blur
are drawn. Anything doubtful asks for a look at the preview
(:mod:`fpdb_3_legacy.replay_skin_preview`) rather than being refused.

Run it on a folder::

    python -m fpdb_3_legacy.replay_skin_check path/to/skin --preview preview.png
"""

from __future__ import annotations

import argparse
import difflib
import json
import math
import re
import sys
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from defusedxml import ElementTree as SafeElementTree
from defusedxml.common import DefusedXmlException
from defusedxml.ElementTree import ParseError
from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

from fpdb_3_legacy.replay_felt import ELLIPSE, SHAPES, STADIUM
from fpdb_3_legacy.replay_skin_renderer import LAYER_FILES, LAYER_REFERENCE_SIZES, SKIN_METADATA_FILE

ERROR = "error"
WARNING = "warning"
NOTE = "note"

#: The state of a layer as a whole.
MISSING = "missing"
UNUSABLE = "unusable"
USABLE = "usable"

#: How far the proportions of a layer may be from its reference before the stretch shows.
ASPECT_TOLERANCE = 0.02
#: The longest side of the small render used to see what a layer really draws.
PROBE_SIDE = 400

_URL_REFERENCE = re.compile(r"url\(\s*['\"]?([^'\")]+)['\"]?\s*\)")
_STYLE_PROPERTY = re.compile(r"([-\w]+)\s*:\s*([^;}]+)")
_HREFS = ("href", "{http://www.w3.org/1999/xlink}href")
_NOT_DRAWN = frozenset({"foreignObject", "script", "animate", "animateTransform", "animateMotion", "set"})


@dataclass(frozen=True)
class Finding:
    """One thing to know about a file, and what to do about it."""

    severity: str
    message: str
    repair: str = ""


@dataclass
class LayerReport:
    """One layer of the skin: its file, whether the replayer can use it, and what to fix."""

    name: str
    filename: str
    state: str = MISSING
    view_box: tuple[float, float, float, float] | None = None
    findings: list[Finding] = field(default_factory=list)


@dataclass
class SkinReport:
    """Everything the check found in one skin folder."""

    folder: Path
    layers: dict[str, LayerReport] = field(default_factory=dict)
    felt_shape: str = ELLIPSE
    findings: list[Finding] = field(default_factory=list)

    @property
    def usable_layers(self) -> list[str]:
        return [name for name, layer in self.layers.items() if layer.state == USABLE]

    @property
    def missing_layers(self) -> list[str]:
        return [name for name, layer in self.layers.items() if layer.state == MISSING]

    def all_findings(self) -> Iterator[tuple[str, Finding]]:
        """Every finding with the file it is about; the folder's own come first."""
        for finding in self.findings:
            yield "", finding
        for layer in self.layers.values():
            for finding in layer.findings:
                yield layer.filename, finding

    def has(self, severity: str) -> bool:
        return any(finding.severity == severity for _file, finding in self.all_findings())


# -- one SVG file ------------------------------------------------------------------------------------------------


def _local_name(tag: object) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _properties(element: Any) -> Iterator[tuple[str, str]]:
    """The presentation attributes and inline style of an element, as (property, value)."""
    for name, value in element.attrib.items():
        if name == "style":
            yield from ((key, text.strip()) for key, text in _STYLE_PROPERTY.findall(value))
        else:
            yield _local_name(name), value


def _stylesheet_properties(root: Any) -> Iterator[tuple[str, str]]:
    for element in root.iter():
        if _local_name(element.tag) == "style" and element.text:
            yield from ((key, text.strip()) for key, text in _STYLE_PROPERTY.findall(element.text))


def _references(root: Any) -> Iterator[str]:
    """Every target an element points at, through ``href`` or ``url()``."""
    for element in root.iter():
        if _local_name(element.tag) == "a":
            continue  # a hyperlink is not drawn
        for name in _HREFS:
            if element.get(name):
                yield element.get(name)
        for _name, value in _properties(element):
            yield from _URL_REFERENCE.findall(value)
    for _name, value in _stylesheet_properties(root):
        yield from _URL_REFERENCE.findall(value)


def _reference_findings(root: Any) -> list[Finding]:
    ids = {element.get("id") for element in root.iter() if element.get("id")}
    targets = {target.strip() for target in _references(root)}
    broken = sorted(target for target in targets if target.startswith("#") and target[1:] not in ids)
    external = sorted(target for target in targets if not target.startswith(("#", "data:")))
    findings = []
    if broken:
        findings.append(
            Finding(
                ERROR,
                f"refers to {', '.join(broken)}, which the file does not contain: that part draws nothing",
                "Give the shape a colour or gradient that exists in this file, then export it again.",
            )
        )
    if external:
        findings.append(
            Finding(
                WARNING,
                f"refers to {len(external)} file(s) or address(es) outside the SVG",
                "Embed the image (Inkscape: Extensions > Images > Embed Images), or redraw it as paths.",
            )
        )
    return findings


def _effect_findings(root: Any) -> list[Finding]:
    """The effects Qt ignores or may draw differently, one finding each."""
    used = {name for element in root.iter() for name, value in _properties(element) if value.strip() != "none"}
    used |= {name for name, value in _stylesheet_properties(root) if value != "none"}
    tags = {_local_name(element.tag) for element in root.iter()}
    findings = []
    if "clip-path" in used:
        findings.append(
            Finding(
                WARNING,
                "uses a clipping path, which Qt ignores: what it hides will show",
                "Cut the shapes themselves (Inkscape: Path > Intersection), or use a mask.",
            )
        )
    if "mix-blend-mode" in used:
        findings.append(
            Finding(WARNING, "uses a blend mode, which Qt ignores", "Flatten the blended colours into plain ones.")
        )
    effects = sorted(used & {"filter", "mask"})
    if effects:
        findings.append(
            Finding(
                WARNING,
                f"uses {' and '.join(effects)}: Qt draws some of these differently",
                "Compare the preview with your design; flatten the effect if it differs.",
            )
        )
    if tags & _NOT_DRAWN:
        findings.append(
            Finding(
                WARNING,
                f"contains {', '.join(sorted(tags & _NOT_DRAWN))}, which a still layer cannot show",
                "Remove it, or replace it with plain shapes.",
            )
        )
    if "text" in tags:
        findings.append(
            Finding(
                WARNING,
                "contains text: it depends on the fonts of each computer, and the replayer writes its own",
                "Remove names, amounts and titles; convert a logo to paths (Inkscape: Path > Object to Path).",
            )
        )
    return findings


def _view_box_findings(name: str, box: QRectF, declared: bool) -> list[Finding]:
    findings = []
    width, height = LAYER_REFERENCE_SIZES[name]
    if not declared:
        findings.append(
            Finding(
                WARNING,
                "has no viewBox, so its size in the file is used",
                f'Set viewBox="0 0 {width} {height}" (Inkscape: File > Document Properties).',
            )
        )
    if abs(box.x()) > 0.01 or abs(box.y()) > 0.01:
        findings.append(
            Finding(
                WARNING,
                f"its viewBox starts at {box.x():g}, {box.y():g} instead of 0, 0",
                "Move the drawing so the page starts at 0, 0; keep transparent margins inside the page.",
            )
        )
    aspect = box.width() / box.height()
    if abs(aspect / (width / height) - 1) > ASPECT_TOLERANCE:
        findings.append(
            Finding(
                WARNING,
                f"is {box.width():g} x {box.height():g}: not the proportions of {width} x {height}, so it is stretched",
                f"Use a page of {width} x {height}, or any size with the same proportions.",
            )
        )
    return findings


def _probe(renderer: QSvgRenderer, box: QRectF) -> QImage:
    """The layer drawn small by Qt, to see what it really covers."""
    scale = PROBE_SIDE / max(box.width(), box.height())
    width, height = max(1, round(box.width() * scale)), max(1, round(box.height() * scale))
    image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    renderer.setAspectRatioMode(Qt.AspectRatioMode.IgnoreAspectRatio)
    renderer.render(painter, QRectF(0, 0, width, height))
    painter.end()
    return image


def _drawn_bounds(image: QImage) -> tuple[int, int, int, int] | None:
    """The box of what is at least half opaque, as (left, top, right, bottom), or None when nothing is."""
    xs, ys = [], []
    for y in range(image.height()):
        for x in range(image.width()):
            if (image.pixel(x, y) >> 24) & 0xFF >= 128:
                xs.append(x)
                ys.append(y)
    return (min(xs), min(ys), max(xs), max(ys)) if xs else None


def _looks_stadium(image: QImage) -> bool | None:
    """Whether a felt fills the shoulders an ellipse leaves empty; None when it draws nothing."""
    bounds = _drawn_bounds(image)
    if bounds is None:
        return None
    left, top, right, bottom = bounds
    width, height = right - left, bottom - top
    # 30 % of the width from the middle and 5.6 % of the height from the edge: inside a
    # 1200 x 620 stadium, outside the ellipse in the same box.
    xs = (left + round(width * 0.2), right - round(width * 0.2))
    ys = (top + round(height * 0.056), bottom - round(height * 0.056))
    return all((image.pixel(x, y) >> 24) & 0xFF >= 128 for x in xs for y in ys)


def _drawing_findings(name: str, image: QImage, felt_shape: str) -> list[Finding]:
    """What the drawn layer shows that its source does not say."""
    pixels = bytes(image.constBits())
    if not any(pixels):
        return [Finding(ERROR, "is valid but draws nothing", "Check hidden layers, opacity and the page's position.")]
    if name == "table_frame":
        centre = (image.pixel(image.width() // 2, image.height() // 2) >> 24) & 0xFF
        if centre > 0:
            return [
                Finding(
                    WARNING,
                    "covers the middle of the table: the frame is painted over the felt",
                    "Leave the inside of the frame transparent.",
                )
            ]
    if name == "table_felt":
        stadium = _looks_stadium(image)
        seen = STADIUM if stadium else ELLIPSE
        if stadium is not None and seen != felt_shape:
            return [
                Finding(
                    WARNING,
                    f"looks like {_article(seen)}, and the skin says {_article(felt_shape)}: seats will not follow it",
                    f'Set {{"felt_shape": "{seen}"}} in {SKIN_METADATA_FILE}.',
                )
            ]
    return []


def _article(shape: str) -> str:
    return f"an {shape}" if shape[0] in "aeiou" else f"a {shape}"


def _parse_layer(path: Path) -> tuple[bytes, Any] | Finding:
    """The file and its ``<svg>`` element, or why it is not a drawing."""
    try:
        content = path.read_bytes()
        root = SafeElementTree.fromstring(content)
    except ParseError as exc:
        return Finding(
            ERROR, f"is not well-formed XML: {exc}", "Export it again (Inkscape: File > Save As > Plain SVG)."
        )
    except DefusedXmlException:
        return Finding(ERROR, "declares XML entities, which are refused", "Save it again as Plain SVG from Inkscape.")
    except (OSError, ValueError) as exc:
        return Finding(ERROR, f"cannot be read: {type(exc).__name__}", "Check the file's permissions.")
    if _local_name(root.tag) != "svg":
        return Finding(ERROR, f"is XML but not an SVG drawing (<{_local_name(root.tag)}>)", "Export it as Plain SVG.")
    return content, root


def _refusal(name: str, renderer: QSvgRenderer) -> Finding | None:
    """Why the replayer would skip the layer, in the terms it uses itself; None when it draws it."""
    if not renderer.isValid():
        return Finding(ERROR, "is refused by Qt's SVG renderer", "Save it as Plain SVG.")
    if renderer.viewBoxF().isEmpty():
        width, height = LAYER_REFERENCE_SIZES[name]
        return Finding(
            ERROR,
            "has an empty viewBox, so it has no size",
            f'Set viewBox="0 0 {width} {height}" (Inkscape: File > Document Properties).',
        )
    return None


def _check_layer(folder: Path, name: str, filename: str, felt_shape: str) -> LayerReport:
    report = LayerReport(name, filename)
    path = folder / filename
    if not path.is_file():
        return report
    report.state = UNUSABLE
    parsed = _parse_layer(path)
    if isinstance(parsed, Finding):
        report.findings.append(parsed)
        return report
    content, root = parsed
    renderer = QSvgRenderer(QByteArray(content))
    refusal = _refusal(name, renderer)
    if refusal is not None:
        report.findings.append(refusal)
        return report
    box = renderer.viewBoxF()
    report.state = USABLE
    report.view_box = (box.x(), box.y(), box.width(), box.height())
    report.findings += _view_box_findings(name, box, root.get("viewBox") is not None)
    report.findings += _reference_findings(root)
    report.findings += _effect_findings(root)
    report.findings += _drawing_findings(name, _probe(renderer, box), felt_shape)
    return report


# -- the folder --------------------------------------------------------------------------------------------------


def _check_metadata(folder: Path) -> tuple[str, list[Finding]]:
    """The felt shape the replayer will use, and what is wrong with ``skin.json``."""
    path = folder / SKIN_METADATA_FILE
    if not path.is_file():
        return ELLIPSE, []
    repair = f'Write {{"felt_shape": "{STADIUM}"}} or {{"felt_shape": "{ELLIPSE}"}}, or delete the file.'
    try:
        metadata = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return ELLIPSE, [Finding(ERROR, f"{SKIN_METADATA_FILE} is not readable JSON: {exc}", repair)]
    if not isinstance(metadata, dict):
        return ELLIPSE, [Finding(ERROR, f"{SKIN_METADATA_FILE} must be a JSON object", repair)]
    shape = metadata.get("felt_shape", ELLIPSE)
    if shape not in SHAPES:
        return ELLIPSE, [Finding(ERROR, f"{SKIN_METADATA_FILE} declares an unknown felt_shape {shape!r}", repair)]
    return shape, []


def _name_findings(folder: Path) -> list[Finding]:
    """SVG files the replayer will not look at, with the name they probably meant."""
    known = set(LAYER_FILES.values())
    findings = []
    for path in sorted(folder.iterdir()):
        if path.suffix.lower() != ".svg" or path.name in known:
            continue
        close = difflib.get_close_matches(path.name.lower().replace("-", "_").replace(" ", "_"), known, n=1)
        findings.append(
            Finding(
                WARNING if close else NOTE,
                f"{path.name} is not a layer name, so it is not used",
                f"Rename it to {close[0]}." if close else "",
            )
        )
    return findings


def _same_page(one: tuple[float, float, float, float], other: tuple[float, float, float, float]) -> bool:
    """Whether two viewBoxes are one page drawn at two scales."""
    scale = other[2] / one[2]
    return all(math.isclose(a * scale, b, abs_tol=other[2] / 1000) for a, b in zip(one, other, strict=True))


def _alignment_findings(layers: dict[str, LayerReport]) -> list[Finding]:
    """Felt and frame are stretched to one rectangle: one page at two scales is the same page."""
    felt, frame = layers["table_felt"], layers["table_frame"]
    if felt.view_box is None or frame.view_box is None or _same_page(felt.view_box, frame.view_box):
        return []
    boxes = [" ".join(f"{value:g}" for value in layer.view_box or ()) for layer in (felt, frame)]
    return [
        Finding(
            WARNING,
            f"{felt.filename} and {frame.filename} have different viewBoxes ({boxes[0]} and {boxes[1]}): "
            "they are stretched to the same rectangle, and line up only if both pages show the same area",
            "Export both from the same page, with the same viewBox.",
        )
    ]


def check_skin(directory: str | Path) -> SkinReport:
    """Check every layer of a skin folder, with the replayer's own names and renderer.

    Needs a ``QGuiApplication``. Nothing is written, in the folder or elsewhere.
    """
    folder = Path(directory)
    report = SkinReport(folder)
    if not folder.is_dir():
        report.layers = {name: LayerReport(name, filename) for name, filename in LAYER_FILES.items()}
        report.findings.append(Finding(ERROR, "this is not a folder", "Choose the folder that holds the SVG files."))
        return report
    report.felt_shape, report.findings = _check_metadata(folder)
    report.findings += _name_findings(folder)
    report.layers = {
        name: _check_layer(folder, name, filename, report.felt_shape) for name, filename in LAYER_FILES.items()
    }
    report.findings += _alignment_findings(report.layers)
    if not report.usable_layers:
        report.findings.append(
            Finding(ERROR, "no usable layer: the replayer keeps its built-in table", "Add at least one layer file.")
        )
    return report


def format_report(report: SkinReport) -> str:
    """The report as plain text. It names the folder, not where it is on the disk."""
    lines = [f"Skin folder: {report.folder.resolve().name}", f"Felt shape: {report.felt_shape}", ""]
    for layer in report.layers.values():
        if layer.state == MISSING:
            lines.append(f"[ -- ] {layer.filename}: not supplied, the built-in drawing is used")
            continue
        worst = ERROR if layer.state == UNUSABLE else _worst(layer.findings)
        label = {"": " OK ", NOTE: " OK ", WARNING: "LOOK", ERROR: "FIX "}[worst]
        suffix = ": not used, the built-in drawing replaces it" if layer.state == UNUSABLE else ""
        lines.append(f"[{label}] {layer.filename}{suffix}")
        lines += _finding_lines(layer.findings)
    if report.findings:
        lines += ["", "The folder as a whole:"]
        lines += _finding_lines(report.findings)
    return "\n".join(lines) + "\n"


def _worst(findings: Sequence[Finding]) -> str:
    severities = {finding.severity for finding in findings}
    return next((severity for severity in (ERROR, WARNING, NOTE) if severity in severities), "")


def _finding_lines(findings: Sequence[Finding]) -> list[str]:
    lines = []
    for finding in findings:
        lines.append(f"       - {finding.message}")
        if finding.repair:
            lines.append(f"         {finding.repair}")
    return lines


# -- command line ------------------------------------------------------------------------------------------------


def _parser() -> argparse.ArgumentParser:
    from fpdb_3_legacy.replay_skin_preview import SCENARIOS

    parser = argparse.ArgumentParser(
        prog="python -m fpdb_3_legacy.replay_skin_check",
        description="Check a replayer skin folder and, on request, render it on a synthetic hand.",
    )
    parser.add_argument("folder", type=Path, help="the folder that holds the SVG layers")
    parser.add_argument("--preview", type=Path, metavar="PNG", help="save the skin beside the built-in table")
    parser.add_argument("--against", type=Path, metavar="FOLDER", help="compare with another skin, not the built-in")
    parser.add_argument("--scenario", choices=sorted(SCENARIOS), default="tournament-9max", help="the hand shown")
    parser.add_argument("--size", default="1280x800", metavar="WxH", help="size of each rendering (default 1280x800)")
    parser.add_argument("--dpr", type=float, default=1.0, help="pixels per point, 2 for a high-density screen")
    parser.add_argument("--theme", default="dark_teal.xml", help="dark_teal.xml or light_blue.xml")
    return parser


def _parse_size(text: str) -> tuple[int, int]:
    match = re.fullmatch(r"(\d{3,4})x(\d{3,4})", text.strip().lower())
    if match is None:
        raise ValueError(f"--size must look like 1280x800, not {text!r}")
    return int(match.group(1)), int(match.group(2))


def main(argv: Sequence[str] | None = None) -> int:
    """Print the report; exit 1 when something must be fixed, 2 when the command itself is wrong."""
    from PySide6.QtWidgets import QApplication

    from fpdb_3_legacy.replay_skin_preview import CaptureSettings, compare_skins, save_comparison

    parser = _parser()
    args = parser.parse_args(argv)
    try:
        width, height = _parse_size(args.size)
    except ValueError as exc:
        parser.error(str(exc))
    app = QApplication.instance() or QApplication(sys.argv[:1])
    report = check_skin(args.folder)
    sys.stdout.write(format_report(report))
    if args.preview is not None:
        settings = CaptureSettings(scenario=args.scenario, width=width, height=height, dpr=args.dpr, theme=args.theme)
        comparison = compare_skins(args.against, args.folder, settings)
        image_path, record_path = save_comparison(comparison, args.preview)
        sys.stdout.write(f"\nPreview: {image_path}\nRecord:  {record_path}\n{comparison.summary()}\n")
    del app
    return 1 if report.has(ERROR) else 0


if __name__ == "__main__":
    sys.exit(main())
