"""The Illustrated card packs shipped for #1194: Kyoto, Vitrail and Rodeo."""

from __future__ import annotations

import importlib.util
import json
import re
from itertools import product
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest
from PySide6.QtCore import QCoreApplication, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication

from fpdb_3_legacy import Deck, deck_picker
from fpdb_3_legacy.color_contrast import contrast_ratio

pytestmark = pytest.mark.qt

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ROOT / "tools" / "deck_sources"
PROOFS = ROOT / "docs" / "decks" / "proofs"
PACKS = ("kyoto_4c", "vitrail_4c", "rodeo_4c")
FACES = [f"{suit}_{token}" for suit in Deck.SUITS for token, _rank in Deck.FACE_RANKS]
RANK_OF = dict(Deck.FACE_RANKS)
#: Clear space, in card units, between the index and any decoration.
MARGIN = 4
SQUARE = "M 0 0 L 9 0 L 9 9 L 0 9 Z"


@pytest.fixture(scope="module", autouse=True)
def _application() -> QCoreApplication:
    """A pixmap needs a live application; the other tests share it when there is one."""
    return QApplication.instance() or QApplication([])


def _generator() -> ModuleType:
    spec = importlib.util.spec_from_file_location("generate_card_decks", ROOT / "tools" / "generate_card_decks.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


GENERATOR = _generator()


def _source(pack: str) -> dict:
    return json.loads((SOURCES / f"{pack}.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def graphics(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A graphics directory holding only the three generated packs and their backs."""
    root = tmp_path_factory.mktemp("gfx")
    for pack in PACKS:
        arguments = ["--output", str(root / "cards" / pack), "--back", str(root / "cards" / "backs" / f"{pack}.svg")]
        assert GENERATOR.main([str(SOURCES / f"{pack}.json"), *arguments]) == 0
        assert GENERATOR.main([str(SOURCES / f"{pack}.json"), *arguments, "--check"]) == 0
    return root


def _render(svg: bytes | str, width: int = 140, height: int = 190) -> QImage:
    renderer = QSvgRenderer(svg.encode("utf-8") if isinstance(svg, str) else svg)
    assert renderer.isValid()
    image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    renderer.render(painter, QRectF(0, 0, width, height))
    painter.end()
    return image


def _deck(graphics: Path, pack: str, width: int, height: int) -> Deck.Deck:
    return Deck.Deck(SimpleNamespace(graphics_path=str(graphics)), pack, pack, width, height, 1.0)


def _changed(first: QImage, second: QImage) -> set[tuple[int, int]]:
    return {
        (x, y) for y in range(first.height()) for x in range(first.width()) if first.pixel(x, y) != second.pixel(x, y)
    }


def _index_pixels(source: dict, suit: str, token: str) -> set[tuple[int, int]]:
    """What the rank and the corner pip paint, without the decoration or the lower pip."""
    speck = {"path": "M 0 0 L 0.01 0 L 0.01 0.01 Z"}
    bare = {**source, "ranks": dict.fromkeys(source["ranks"], speck), "suits": dict.fromkeys(source["suits"], speck)}
    full, empty = (
        _render(GENERATOR._card_svg(drawn, suit, token, compact=True))  # noqa: SLF001
        for drawn in (source, bare)
    )
    return {(x, y) for x, y in _changed(full, empty) if x < 70}


def test_each_source_generates_a_complete_loadable_pack(graphics: Path) -> None:
    inventory = Deck.scan_deck_inventory(graphics / "cards")
    assert set(PACKS) == set(inventory.decks)
    assert set(PACKS) == set(inventory.backs)


@pytest.mark.parametrize("pack", PACKS)
def test_the_committed_pack_is_what_its_source_generates(pack: str) -> None:
    cards = ROOT / "gfx" / "cards"
    arguments = ["--output", str(cards / pack), "--back", str(cards / "backs" / f"{pack}.svg"), "--check"]
    assert GENERATOR.main([str(SOURCES / f"{pack}.json"), *arguments]) == 0


def test_the_packs_and_backs_are_selectable_and_the_default_is_unchanged() -> None:
    inventory = Deck.scan_deck_inventory(ROOT / "gfx" / "cards")
    assert set(PACKS) <= set(inventory.decks)
    assert set(PACKS) <= set(inventory.backs)
    assert set(PACKS) <= set(deck_picker.DECK_NAME_MESSAGES)
    assert set(PACKS) <= set(deck_picker.BACK_NAME_MESSAGES)
    assert Deck.DEFAULT_DECK_TYPE == "simple"
    assert Deck.DEFAULT_CARD_BACK == "back04"


@pytest.mark.parametrize("pack", PACKS)
def test_every_face_is_a_different_picture_at_the_viewer_size(graphics: Path, pack: str) -> None:
    deck = _deck(graphics, pack, 30, 42)
    images = [deck.card(face[0], RANK_OF[face[2:]]).toImage() for face in FACES]
    assert all(images[i] != images[j] for i in range(len(images)) for j in range(i))


@pytest.mark.parametrize("pack", PACKS)
def test_the_index_is_inside_the_exposed_strip_and_clear_of_the_decoration(pack: str) -> None:
    """The rank and corner pip end before x=63, for the 10 and the T, and no illustration comes near them."""
    source = _source(pack)
    for suit, token in product(Deck.SUITS, (*source["ranks"], "T")):
        drawn = GENERATOR._with_ten_as_t(source) if token == "T" else source  # noqa: SLF001
        rank = "10" if token == "T" else token
        index = _index_pixels(drawn, suit, rank)
        assert index, (suit, token)
        left, right = min(x for x, _y in index), max(x for x, _y in index)
        top, bottom = min(y for _x, y in index), max(y for _x, y in index)
        assert left >= 8 and right < 63, (suit, token)
        detail = _changed(
            _render(GENERATOR._card_svg(drawn, suit, rank)),  # noqa: SLF001
            _render(GENERATOR._card_svg(drawn, suit, rank, compact=True)),  # noqa: SLF001
        )
        assert detail, (suit, token)
        assert not any(
            left - MARGIN <= x <= right + MARGIN and top - MARGIN <= y <= bottom + MARGIN for x, y in detail
        ), (suit, token)


@pytest.mark.parametrize("pack", PACKS)
def test_decoration_never_reaches_the_outline(pack: str) -> None:
    """The outline separates overlapped cards, so it is the same with and without decoration."""
    source = _source(pack)
    for suit in Deck.SUITS:
        standard = _render(GENERATOR._card_svg(source, suit, "7"))  # noqa: SLF001
        compact = _render(GENERATOR._card_svg(source, suit, "7", compact=True))  # noqa: SLF001
        assert not [(x, y) for x, y in _changed(standard, compact) if not (4 <= x < 136 and 4 <= y < 186)]


@pytest.mark.parametrize("pack", PACKS)
def test_the_index_contrasts_with_its_stock(pack: str) -> None:
    palette = _source(pack)["palette"]
    for suit in Deck.SUITS:
        face = GENERATOR._colour(palette, "face", suit)  # noqa: SLF001
        assert contrast_ratio(GENERATOR._colour(palette, "rank", suit), face) >= 4.5  # noqa: SLF001
        assert contrast_ratio(palette["suits"][suit], face) >= 4.5


def test_both_pips_of_vitrail_are_in_the_suit_colour() -> None:
    """The mockup had a diamond whose index and lower pip differed; both must be blue."""
    source = _source("vitrail_4c")
    for suit in Deck.SUITS:
        pip = f'<path d="{source["suits"][suit]["path"]}" fill="{source["palette"]["suits"][suit]}"'
        assert GENERATOR._card_svg(source, suit, "q").count(pip) == 2  # noqa: SLF001
    blue = QColor(source["palette"]["suits"]["d"])
    assert blue.blue() > 2 * max(blue.red(), blue.green())


@pytest.mark.parametrize(("pack", "suit"), list(product(PACKS, Deck.SUITS)))
def test_an_edge_shows_between_overlapped_viewer_cards(graphics: Path, pack: str, suit: str) -> None:
    """Two cards of one suit, 52% exposed at 30x42 and DPR 1: only the outline separates them."""
    deck = _deck(graphics, pack, 30, 42)
    image = QImage(60, 42, QImage.Format.Format_RGB32)
    image.fill(QColor(GENERATOR.REVIEW_FELT))
    painter = QPainter(image)
    painter.drawPixmap(QPointF(0, 0), deck.card(suit, 7))
    painter.drawPixmap(QPointF(16, 0), deck.card(suit, 9))
    painter.end()
    stock = GENERATOR._colour(_source(pack)["palette"], "face", suit)  # noqa: SLF001
    for y in range(28, 34):
        assert max(contrast_ratio(image.pixelColor(x, y).name(), stock) for x in range(14, 19)) >= 3, y


@pytest.mark.parametrize("pack", PACKS)
def test_the_illustration_is_left_out_of_a_viewer_card_and_kept_on_a_larger_one(graphics: Path, pack: str) -> None:
    source = _source(pack)
    for size, compact in (((30, 42), True), ((36, 50), False)):
        drawn = _deck(graphics, pack, *size).card("h", 13).toImage().convertToFormat(QImage.Format.Format_RGB32)
        colours = {drawn.pixel(x, y) for y in range(drawn.height()) for x in range(drawn.width())}
        tint = QColor(source["palette"]["tint" if pack != "kyoto_4c" else "light"]["h"]).rgb()
        assert (tint in colours) is not compact, size


@pytest.mark.parametrize("pack", PACKS)
def test_the_back_reads_the_same_upside_down(pack: str) -> None:
    """A back that told one way up from the other would mark the card."""
    upright = _render(GENERATOR._back_svg(_source(pack)))  # noqa: SLF001
    turned = upright.mirrored(True, True)
    for y, x in product(range(upright.height()), range(upright.width())):
        first, second = upright.pixelColor(x, y).getRgb(), turned.pixelColor(x, y).getRgb()
        assert max(abs(a - b) for a, b in zip(first, second, strict=True)) <= 16, (x, y)


@pytest.mark.parametrize("pack", PACKS)
def test_the_illustrations_stay_light(graphics: Path, pack: str) -> None:
    """The scene is drawn on every face, so its cost is bounded: shapes per face, then bytes per file."""
    for path in (graphics / "cards" / pack).glob("*.svg"):
        text = path.read_text(encoding="utf-8")
        assert len(re.findall(r"<(?:path|rect)", text)) <= 12, path.name
        assert len(text) <= 24_000, path.name
    assert (graphics / "cards" / "backs" / f"{pack}.svg").stat().st_size <= 80_000


@pytest.mark.parametrize("pack", PACKS)
def test_the_artwork_is_self_contained(graphics: Path, pack: str) -> None:
    for path in [*(graphics / "cards" / pack).glob("*.svg"), graphics / "cards" / "backs" / f"{pack}.svg"]:
        text = path.read_text(encoding="utf-8")
        assert set(re.findall(r"<([a-zA-Z]+)", text)) <= {"svg", "rect", "g", "path"}
        # The loader removes the group up to its first closing tag, so it must not hold another group.
        assert all("<g" not in group for group in re.findall(r'<g id="fpdb-detail">(.*?)</g>', text, re.DOTALL))


@pytest.mark.parametrize("pack", PACKS)
def test_the_committed_proof_is_what_the_source_draws(tmp_path: Path, pack: str) -> None:
    proof = tmp_path / "review.svg"
    source = str(SOURCES / f"{pack}.json")
    assert GENERATOR.main([source, "--output", str(tmp_path / "pack"), "--proof-review", str(proof)]) == 0
    assert proof.read_bytes() == (PROOFS / f"{pack}-review.svg").read_bytes()
    assert not _render(proof.read_bytes(), 1160, 340).isNull()


@pytest.mark.parametrize(
    ("pack", "change", "message"),
    [
        ("kyoto_4c", {"scenes": {}}, "scenes must contain exactly"),
        ("kyoto_4c", {"scenes": dict.fromkeys("shdc", [])}, "scenes.s must be a non-empty list"),
        ("kyoto_4c", {"scenes": dict.fromkeys("shdc", [{"path": SQUARE}])}, "must contain exactly path and colour"),
        (
            "kyoto_4c",
            {"scenes": dict.fromkeys("shdc", [{"path": SQUARE, "colour": "strand"}])},
            "colour must be one of",
        ),
        ("rodeo_4c", {"scenes": dict.fromkeys("shdc", [{"path": "M 0 0", "colour": "tint"}])}, "closed path"),
        ("rodeo_4c", {"layout": "vitrail"}, "colour must be one of"),
        ("tempo_4c", {"scenes": {}}, "scenes are not drawn"),
    ],
)
def test_a_source_the_layout_cannot_draw_is_rejected(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], pack: str, change: dict, message: str
) -> None:
    manifest = tmp_path / "source.json"
    manifest.write_text(json.dumps({**_source(pack), **change}), encoding="utf-8")
    assert GENERATOR.main([str(manifest), "--output", str(tmp_path / "pack")]) == 1
    assert message in capsys.readouterr().err
