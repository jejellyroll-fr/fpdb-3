"""The Performance card packs shipped for #1192: Eclipse, Circuit and Carbon."""

from __future__ import annotations

import importlib.util
import json
import re
from itertools import product
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest
from PySide6.QtCore import QCoreApplication, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication

from fpdb_3_legacy import Card, Deck, deck_picker
from fpdb_3_legacy.color_contrast import contrast_ratio
from fpdb_3_legacy.GuiReplayer import (
    CARD_HEIGHT,
    CARD_WIDTH,
    MIN_CARD_SCALE,
    RUN_COLORS,
    GuiReplayer,
    action_colors,
    card_pixmap,
)

pytestmark = pytest.mark.qt

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ROOT / "tools" / "deck_sources"
PROOFS = ROOT / "docs" / "decks" / "proofs"
PACKS = ("eclipse_4c", "circuit_4c", "carbon_4c")
RAILED = ("circuit_4c", "carbon_4c")
FACES = [f"{suit}_{token}" for suit in Deck.SUITS for token, _rank in Deck.FACE_RANKS]
RANK_OF = dict(Deck.FACE_RANKS)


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


def _render(svg: bytes | str, width: int, height: int) -> QImage:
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


def _without_index(source: dict) -> dict:
    """The same pack with a speck for every rank and corner pip."""
    speck = {"path": "M 0 0 L 0.01 0 L 0.01 0.01 Z"}
    return {**source, "ranks": dict.fromkeys(source["ranks"], speck), "suits": dict.fromkeys(source["suits"], speck)}


def _lab(colour: str) -> tuple[float, float, float]:
    linear = [
        value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4
        for value in QColor(colour).getRgbF()[:3]
    ]
    weights = (
        (0.4124 / 0.9505, 0.3576 / 0.9505, 0.1805 / 0.9505),
        (0.2126, 0.7152, 0.0722),
        (0.0193 / 1.089, 0.1192 / 1.089, 0.9505 / 1.089),
    )
    x, y, z = (
        value ** (1 / 3) if value > 0.008856 else 7.787 * value + 16 / 116
        for value in (sum(w * c for w, c in zip(row, linear, strict=True)) for row in weights)
    )
    return 116 * y - 16, 500 * (x - y), 200 * (y - z)


def _difference(first: str, second: str) -> float:
    return sum((a - b) ** 2 for a, b in zip(_lab(first), _lab(second), strict=True)) ** 0.5


def test_each_concept_generates_a_complete_loadable_pack(graphics: Path) -> None:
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
def test_the_whole_index_stays_in_the_strip_an_overlap_leaves(pack: str) -> None:
    """Everything the rank and corner pip paint is left of x=63, for the 10 and for the T."""
    source = _source(pack)
    bare = _without_index(source)
    for suit, token in product(Deck.SUITS, (*source["ranks"], "T")):
        drawn = GENERATOR._with_ten_as_t(source) if token == "T" else source  # noqa: SLF001
        rank = "10" if token == "T" else token
        # Compact, so that Carbon's inlay, which shares the corner pip's shape, is the only other difference.
        full = _render(GENERATOR._card_svg(drawn, suit, rank, compact=True), 140, 190)  # noqa: SLF001
        empty = _render(GENERATOR._card_svg(bare, suit, rank, compact=True), 140, 190)  # noqa: SLF001
        changed = {(x, y) for y in range(190) for x in range(73) if full.pixel(x, y) != empty.pixel(x, y)}
        assert changed, (suit, token)
        assert max(x for x, _y in changed) < 63, (suit, token)
        assert min(x for x, _y in changed) >= 5, (suit, token)


@pytest.mark.parametrize("pack", PACKS)
def test_the_index_contrasts_with_what_is_really_under_it(pack: str) -> None:
    """Circuit's index lies on its rail, Carbon's on the stock and the weave."""
    palette = _source(pack)["palette"]
    for suit in Deck.SUITS:
        grounds = [palette["rail"][suit]] if pack == "circuit_4c" else [palette["face"], palette["detail"][suit]]
        rank = GENERATOR._colour(palette, "rank", suit)  # noqa: SLF001
        for ground in grounds:
            assert contrast_ratio(rank, ground) >= 4.5
            assert contrast_ratio(palette["suits"][suit], ground) >= 3


@pytest.mark.parametrize("pack", RAILED)
def test_a_rail_does_not_have_the_colour_of_an_action_or_a_highlight(pack: str) -> None:
    """Against every colour the replayer frames a seat or a card with, in CIE76 units.

    The action history's text colours are left out: they never surround a card. The concept
    document gives their distances, Carbon's silver being close to two of the greys.
    """
    indicators = set(RUN_COLORS)
    for action in ("folds", "bets", "calls", "collected", "ante"):
        indicators |= {colour.name() for colour in action_colors(action)[1:]}
    for action in ("posts", "discards"):
        indicators |= {colour.name() for colour in action_colors(action)[1:]}
    for suit, rail in _source(pack)["palette"]["rail"].items():
        distance, closest = min((_difference(rail, colour), colour) for colour in indicators)
        assert distance >= 15, (suit, rail, closest)


@pytest.mark.parametrize("pack", RAILED)
def test_a_rail_marks_one_side_only_and_stays_inside_the_outline(pack: str) -> None:
    """The replayer's highlight is a frame on all four sides; a rail never reaches the edge of the card."""
    source = _source(pack)
    for suit in Deck.SUITS:
        image = _render(GENERATOR._card_svg(source, suit, "a", compact=True), 140, 190)  # noqa: SLF001
        rail = QColor(source["palette"]["rail"][suit]).name()
        assert image.pixelColor(7, 95).name() == rail
        assert image.pixelColor(3, 95).name() == source["palette"]["outline"].lower()
        assert all(image.pixelColor(x, 95).name() != rail for x in range(64, 140))
        assert all(image.pixelColor(x, y).name() != rail for x in range(64, 140) for y in (1, 3, 5, 184, 186, 188))


@pytest.mark.parametrize("pack", PACKS)
def test_decoration_is_left_out_of_a_compact_card_only(graphics: Path, pack: str) -> None:
    source = _source(pack)
    compact = GENERATOR._card_svg(source, "h", "k", compact=True)  # noqa: SLF001
    standard = GENERATOR._card_svg(source, "h", "k")  # noqa: SLF001
    assert GENERATOR.DETAIL_OPEN in standard
    assert GENERATOR.DETAIL_OPEN not in compact
    assert GENERATOR.COMPACT_BELOW == Deck.COMPACT_BELOW == 36
    for width, height, expected in ((30, 42, compact), (35, 48, compact), (36, 49, standard), (70, 95, standard)):
        drawn = _deck(graphics, pack, width, height).card("h", 13).toImage()
        fitted = Deck.aspect_fit_rect(140, 190, QRectF(0, 0, width, height))
        reference = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
        reference.fill(Qt.GlobalColor.transparent)
        painter = QPainter(reference)
        QSvgRenderer(expected.encode("utf-8")).render(painter, fitted)
        painter.end()
        assert drawn.convertToFormat(reference.format()) == reference, (width, height)


def _decorated(pixmap: QPixmap, plain: QPixmap) -> bool:
    return pixmap.toImage() != plain.toImage()


@pytest.mark.parametrize("pack", PACKS)
def test_a_card_scaled_down_by_its_caller_leaves_the_decoration_out(graphics: Path, pack: str) -> None:
    deck = _deck(graphics, pack, CARD_WIDTH, CARD_HEIGHT)
    full, small = deck.card("h", 13), deck.card("h", 13, drawn_width=28)
    assert small.size() == full.size()
    assert _decorated(full, small)
    assert deck.card("h", 13, drawn_width=37) is small  # 37 wide with its side margins, 35 of artwork
    assert deck.card("h", 13, drawn_width=46) is full


def test_the_replayer_asks_for_the_card_it_is_about_to_draw(graphics: Path) -> None:
    deck = _deck(graphics, "carbon_4c", CARD_WIDTH, CARD_HEIGHT)
    images: list = [deck.back()] + [None] * 52
    for suit, rank in product(Deck.SUITS, range(2, 15)):
        images[Card.cardFromValueSuit(rank, suit)] = deck.card(suit, rank)
    view = SimpleNamespace(cardImages=images, deck_inst=deck)
    for suit, rank in product(Deck.SUITS, range(2, 15)):
        index = Card.cardFromValueSuit(rank, suit)
        assert card_pixmap(view, index, CARD_WIDTH) is images[index]
        assert card_pixmap(view, index, 28) is deck.card(suit, rank, drawn_width=28)
    assert card_pixmap(view, 0, 28) is images[0]


def test_an_open_face_card_is_painted_without_its_weave(graphics: Path) -> None:
    """The Open Face boards draw cards down to 28 wide, from pictures made at 70."""
    deck = _deck(graphics, "carbon_4c", CARD_WIDTH, CARD_HEIGHT)
    king = Card.encodeCard("Kh")
    images: list = [None] * 53
    images[king] = deck.card("h", 13)

    def paint(view: SimpleNamespace) -> QImage:
        image = QImage(40, 50, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        GuiReplayer._draw_cards(view, painter, ["Kh"], QRectF(4, 4, 28, 36), overlap=False)  # noqa: SLF001
        painter.end()
        return image

    size = {"cardwidth": CARD_WIDTH, "cardheight": CARD_HEIGHT}
    size |= {"render_card_width": 28, "render_card_height": 36, "render_card_spacing": 32}
    plain: list = [None] * 53
    plain[king] = deck.card("h", 13, drawn_width=28)
    drawn = paint(SimpleNamespace(cardImages=images, deck_inst=deck, **size))
    assert drawn == paint(SimpleNamespace(cardImages=plain, **size))
    assert drawn != paint(SimpleNamespace(cardImages=images, **size))


def test_the_smallest_table_still_draws_its_cards_above_the_compact_limit() -> None:
    """The table never scales its cards below this, so its scene painter needs no compact pictures."""
    box = QRectF(0, 0, int(CARD_WIDTH * MIN_CARD_SCALE), int(CARD_HEIGHT * MIN_CARD_SCALE))
    assert Deck.aspect_fit_rect(140, 190, box).width() >= Deck.COMPACT_BELOW


def test_a_small_back_keeps_everything_it_draws(tmp_path: Path) -> None:
    """Only a face marks decoration: a back with a group of that name is somebody's artwork."""
    (tmp_path / "cards" / "backs").mkdir(parents=True)
    body = '<g id="fpdb-detail"><rect width="140" height="190" fill="#ff0000"/></g>'
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 140 190">{body}</svg>'
    (tmp_path / "cards" / "backs" / "mine.svg").write_text(svg, encoding="utf-8")
    assert _deck(tmp_path, "mine", 30, 42).back().toImage().pixelColor(15, 21).name() == "#ff0000"


def test_a_compact_proof_draws_its_cards_as_the_loader_does_at_that_width(tmp_path: Path) -> None:
    """A compact proof card is 70 wide, where the loader still draws the decoration."""
    proof = tmp_path / "four.svg"
    arguments = ["--output", str(tmp_path / "pack"), "--proof-four", str(proof), "--size", "compact"]
    assert GENERATOR.main([str(SOURCES / "carbon_4c.json"), *arguments]) == 0
    assert proof.read_text(encoding="utf-8").count(GENERATOR.DETAIL_OPEN) == 4


@pytest.mark.parametrize("pack", PACKS)
def test_the_artwork_is_self_contained(graphics: Path, pack: str) -> None:
    for path in [*(graphics / "cards" / pack).glob("*.svg"), graphics / "cards" / "backs" / f"{pack}.svg"]:
        text = path.read_text(encoding="utf-8")
        assert set(re.findall(r"<([a-zA-Z]+)", text)) <= {"svg", "rect", "g", "path", "linearGradient", "stop"}
        # The loader removes the group up to its first closing tag, so it must not hold another group.
        assert all("<g" not in group for group in re.findall(r'<g id="fpdb-detail">(.*?)</g>', text, re.DOTALL))


@pytest.mark.parametrize("pack", PACKS)
def test_the_back_reads_the_same_upside_down(graphics: Path, pack: str) -> None:
    upright = _render((graphics / "cards" / "backs" / f"{pack}.svg").read_bytes(), 140, 190)
    turned = upright.mirrored(True, True)
    for y in range(190):
        for x in range(140):
            one, other = upright.pixelColor(x, y).getRgb(), turned.pixelColor(x, y).getRgb()
            assert max(abs(a - b) for a, b in zip(one, other, strict=True)) <= 8, (x, y)


@pytest.mark.parametrize("pack", PACKS)
def test_the_committed_proof_is_what_the_source_draws(tmp_path: Path, pack: str) -> None:
    proof = tmp_path / "review.svg"
    source = str(SOURCES / f"{pack}.json")
    assert GENERATOR.main([source, "--output", str(tmp_path / "pack"), "--proof-review", str(proof)]) == 0
    assert proof.read_bytes() == (PROOFS / f"{pack}-review.svg").read_bytes()
    image = _render(proof.read_bytes(), 1160, 340)
    ace = _render((tmp_path / "pack" / "s_a.svg").read_bytes(), 140, 190)
    for x, y in ((25, 95), (30, 40), (70, 150)):
        assert image.pixelColor(16 + x, 16 + y) == ace.pixelColor(x, y)


@pytest.mark.parametrize(
    ("pack", "change", "message"),
    [
        ("circuit_4c", {"outline_suits": {}}, "outline_suits mapping mismatch"),
        ("eclipse_4c", {"outline_suits": {}}, "outline_suits are not drawn"),
        ("carbon_4c", {"layout": "eclipse"}, "palette.brush is not drawn"),
        ("eclipse_4c", {"layout": "carbon"}, "palette.rail must contain exactly"),
    ],
)
def test_a_source_the_layout_cannot_draw_is_rejected(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], pack: str, change: dict, message: str
) -> None:
    manifest = tmp_path / "source.json"
    manifest.write_text(json.dumps({**_source(pack), **change}), encoding="utf-8")
    assert GENERATOR.main([str(manifest), "--output", str(tmp_path / "pack")]) == 1
    assert message in capsys.readouterr().err


def test_artwork_that_marks_no_decoration_is_drawn_as_it_is(tmp_path: Path) -> None:
    svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 140 190"><g id="detail"><rect width="140" height="190" fill="#ff0000"/></g></svg>'
    folder = tmp_path / "cards" / "mine"
    folder.mkdir(parents=True)
    for face in FACES:
        (folder / f"{face}.svg").write_text(svg, encoding="utf-8")
    assert _deck(tmp_path, "mine", 30, 42).card("s", 14).toImage().pixelColor(15, 21).name() == "#ff0000"
