#!/usr/bin/env python3
"""Draw deck comparison sheets through the production ``Deck`` loader (#1190, #1191).

One row per deck, on one felt: A K Q J at 70x95, the six-card hand at 52%
exposed width, a 30x42 viewer row, a seven-card Stud strip and the back.
Synthetic cards only. ``--vision`` repeats the sheet as a greyscale or
colour-vision simulation (Machado et al. 2009, full severity).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fpdb_3_legacy import Deck  # noqa: E402  # pylint: disable=wrong-import-position  # needs the path above

FELTS = {"green": "#456B54", "dark": "#1E2329", "light": "#C9D6CC"}
HAND = (("s", 14), ("h", 13), ("d", 12), ("c", 11), ("s", 10), ("h", 8))
STUD = (("c", 6), ("c", 9), ("d", 12), ("d", 8), ("s", 7), ("s", 10), ("h", 3))
ROW_HEIGHT, WIDTH = 122, 1060
#: Linear-RGB matrices, row by row.
VISION = {
    "grey": ((0.2126, 0.7152, 0.0722),) * 3,
    "protan": ((0.152286, 1.052583, -0.204868), (0.114503, 0.786281, 0.099216), (-0.003882, -0.048116, 1.051998)),
    "deutan": ((0.367322, 0.860646, -0.227968), (0.280085, 0.672501, 0.047413), (-0.011820, 0.042940, 0.968881)),
    "tritan": ((1.255528, -0.076749, -0.178779), (-0.078411, 0.930809, 0.147602), (0.004733, 0.691367, 0.303900)),
}


def _linear(value: int) -> float:
    channel = value / 255
    return channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4


def _encoded(value: float) -> int:
    value = min(1.0, max(0.0, value))
    return round(255 * (12.92 * value if value <= 0.0031308 else 1.055 * value ** (1 / 2.4) - 0.055))


def simulate(image: QImage, vision: str) -> QImage:
    """The image as seen with the given colour vision."""
    matrix, seen = VISION[vision], {}
    result = image.convertToFormat(QImage.Format.Format_RGB32)
    for y in range(result.height()):
        for x in range(result.width()):
            pixel = result.pixel(x, y)
            if pixel not in seen:
                rgb = [_linear(pixel >> shift & 255) for shift in (16, 8, 0)]
                red, green, blue = (_encoded(sum(w * c for w, c in zip(row, rgb, strict=True))) for row in matrix)
                seen[pixel] = 0xFF000000 | red << 16 | green << 8 | blue
            result.setPixel(x, y, seen[pixel])
    return result


def draw_sheet(graphics: Path, decks: list[str], felt: str, dpr: float) -> QImage:
    """One row per deck; a deck the loader would replace is an error, not a silent substitute."""
    inventory = Deck.scan_deck_inventory(graphics / "cards")
    missing = sorted(set(decks) - set(inventory.decks))
    if missing:
        raise SystemExit(f"not complete, selectable packs: {', '.join(missing)}")
    image = QImage(round(WIDTH * dpr), round(ROW_HEIGHT * len(decks) * dpr), QImage.Format.Format_RGB32)
    image.setDevicePixelRatio(dpr)
    image.fill(QColor(FELTS[felt]))
    painter = QPainter(image)
    font = QFont()
    font.setPixelSize(12)
    painter.setFont(font)
    painter.setPen(QColor("#111111" if felt == "light" else "#FFFFFF"))
    for row, name in enumerate(decks):
        top = row * ROW_HEIGHT

        def deck(width: int, height: int, name: str = name) -> Deck.Deck:
            back = name if name in inventory.backs else Deck.DEFAULT_CARD_BACK
            return Deck.Deck(SimpleNamespace(graphics_path=str(graphics)), name, back, width, height, dpr)

        painter.drawText(QRectF(8, top + 2, 300, 16), Qt.AlignmentFlag.AlignVCenter, name)
        large, overlap, viewer, stud = deck(70, 95), deck(52, 70), deck(30, 42), deck(36, 50)
        for index, card in enumerate(HAND[:4]):
            painter.drawPixmap(QPointF(8 + index * 74, top + 20), large.card(*card))
        for index, card in enumerate(HAND):
            painter.drawPixmap(QPointF(320 + index * 27, top + 20), overlap.card(*card))
            painter.drawPixmap(QPointF(526 + index * 33, top + 20), viewer.card(*card))
            painter.drawPixmap(QPointF(526 + index * 16, top + 68), viewer.card(*card))
        for index, card in enumerate(STUD):
            painter.drawPixmap(
                QPointF(738 + index * 34, top + 20 + (0 if index in (0, 1, 6) else 14)), stud.card(*card)
            )
        painter.drawPixmap(QPointF(984, top + 20), large.back())
    painter.end()
    return image


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("decks", nargs="+")
    parser.add_argument("--graphics", type=Path, default=ROOT / "gfx", help="directory holding cards/")
    parser.add_argument("--felt", choices=sorted(FELTS), default="green")
    parser.add_argument("--dpr", type=float, default=2.0)
    parser.add_argument("--vision", choices=sorted(VISION))
    args = parser.parse_args(argv)
    app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])
    image = draw_sheet(args.graphics, args.decks, args.felt, args.dpr)
    if args.vision:
        image = simulate(image, args.vision)
    if not image.save(str(args.output)):
        print(f"cannot write {args.output}", file=sys.stderr)
        return 1
    del app
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
