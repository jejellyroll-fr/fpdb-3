"""The Expressive card packs shipped for #1195: Orbit, Prism and Pop!"""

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
PACKS = ("orbit_4c", "prism_4c", "pop_4c")
FACES = [f"{suit}_{token}" for suit in Deck.SUITS for token, _rank in Deck.FACE_RANKS]
RANK_OF = dict(Deck.FACE_RANKS)
#: Clear space, in card units, between the index and any decoration.
MARGIN = 4
#: Colours only a large card shows: scenery, the surface of a pip, and the offset print of Pop!
LARGE_ONLY = ("detail", "shade", "light", "shadow")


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


def _index_pixels(source: dict, suit: str, token: str, *, compact: bool) -> set[tuple[int, int]]:
    """What the rank and the corner pip paint; on a large Pop! card, with their keyline and offset print."""
    speck = {"path": "M 0 0 L 0.01 0 L 0.01 0.01 Z"}
    bare = {**source, "ranks": dict.fromkeys(source["ranks"], speck), "suits": dict.fromkeys(source["suits"], speck)}
    full, empty = (
        _render(GENERATOR._card_svg(drawn, suit, token, compact=compact))  # noqa: SLF001
        for drawn in (source, bare)
    )
    return {(x, y) for x, y in _changed(full, empty) if x < 68}  # the lower pip starts at 69


def _scenery_pixels(source: dict, suit: str, token: str) -> set[tuple[int, int]]:
    """Where the stars, facets, halftone and pip surfaces are: what changes when they change colour."""
    palette = source["palette"]
    loud = {name: dict.fromkeys(Deck.SUITS, "#FF00FF") for name in ("detail", "shade", "light") if name in palette}
    return _changed(
        _render(GENERATOR._card_svg(source, suit, token)),  # noqa: SLF001
        _render(GENERATOR._card_svg({**source, "palette": {**palette, **loud}}, suit, token)),  # noqa: SLF001
    )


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
def test_the_index_is_inside_the_exposed_strip_and_clear_of_the_scenery(pack: str) -> None:
    """Before x=63 for the 10 and the T, keyline and offset print included, with nothing else near."""
    source = _source(pack)
    for suit, token in product(Deck.SUITS, (*source["ranks"], "T")):
        drawn = GENERATOR._with_ten_as_t(source) if token == "T" else source  # noqa: SLF001
        rank = "10" if token == "T" else token
        index = _index_pixels(drawn, suit, rank, compact=False)
        assert index, (suit, token)
        left, right = min(x for x, _y in index), max(x for x, _y in index)
        top, bottom = min(y for _x, y in index), max(y for _x, y in index)
        assert left >= 6 and right < 63, (suit, token)
        scenery = _scenery_pixels(drawn, suit, rank)
        assert scenery, (suit, token)
        assert not any(
            left - MARGIN <= x <= right + MARGIN and top - MARGIN <= y <= bottom + MARGIN for x, y in scenery
        ), (suit, token)


@pytest.mark.parametrize("pack", PACKS)
def test_decoration_never_reaches_the_outline(pack: str) -> None:
    """The outline separates overlapped cards, so it is the same with and without decoration."""
    source = _source(pack)
    for suit in Deck.SUITS:
        standard = _render(GENERATOR._card_svg(source, suit, "7"))  # noqa: SLF001
        compact = _render(GENERATOR._card_svg(source, suit, "7", compact=True))  # noqa: SLF001
        assert not [(x, y) for x, y in _changed(standard, compact) if not (5 <= x < 135 and 5 <= y < 185)], suit


@pytest.mark.parametrize("pack", PACKS)
def test_a_small_card_keeps_whole_shapes_only(pack: str) -> None:
    """No halftone, star, facet or offset print below the compact limit, but both pips and Pop!'s burst."""
    source = _source(pack)
    palette = source["palette"]
    for suit in Deck.SUITS:
        compact = GENERATOR._card_svg(source, suit, "q", compact=True)  # noqa: SLF001
        assert not [name for name in LARGE_ONLY if name in palette and f'fill="{palette[name][suit]}"' in compact]
        assert compact.count(f'<path d="{source["suits"][suit]["path"]}"') == 2
        assert ("bursts" in source) == (f'fill="{palette.get("burst", {}).get(suit)}"' in compact)


@pytest.mark.parametrize("pack", ["orbit_4c", "prism_4c"])
def test_the_surface_of_a_pip_keeps_its_silhouette(pack: str) -> None:
    """Craters, belts, curtains and facets stay inside the suit. Only the planet's ring reaches out of it."""
    source = _source(pack)

    def ink(*paths: str, above: int = 128) -> set[tuple[int, int]]:
        body = "".join(f'<path d="{path}"/>' for path in paths)
        image = _render(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">{body}</svg>', 200, 200)
        return {(x, y) for y in range(200) for x in range(200) if image.pixelColor(x, y).alpha() > above}

    for suit in Deck.SUITS:
        surface = ink(source["shades"][suit]["path"], source["lights"][suit]["path"])
        outside = surface - ink(source["suits"][suit]["path"], above=0)
        assert surface
        assert bool(outside) == ((pack, suit) == ("orbit_4c", "d")), suit


@pytest.mark.parametrize("pack", PACKS)
def test_the_marks_contrast_with_what_can_be_under_them(pack: str) -> None:
    palette = _source(pack)["palette"]
    for suit in Deck.SUITS:
        face = GENERATOR._colour(palette, "face", suit)  # noqa: SLF001
        rank = GENERATOR._colour(palette, "rank", suit)  # noqa: SLF001
        # Pop!'s index also borders its offset print, and its lower pip lies on the burst.
        grounds = [face, *(palette[name][suit] for name in ("shadow", "burst") if name in palette)]
        assert all(contrast_ratio(rank, ground) >= 4.5 for ground in grounds), suit
        assert all(contrast_ratio(palette["suits"][suit], ground) >= 4.5 for ground in grounds), suit
        # A lit or shaded facet can be the edge of the lower pip.
        assert all(contrast_ratio(palette[name][suit], face) >= 3 for name in ("shade", "light") if name in palette)


@pytest.mark.parametrize("pack", PACKS)
def test_an_edge_shows_between_overlapped_viewer_cards(graphics: Path, pack: str) -> None:
    """Two cards of one suit, 52% exposed at 30x42 and DPR 1: only the outline separates them."""
    deck = _deck(graphics, pack, 30, 42)
    palette = _source(pack)["palette"]
    for suit in Deck.SUITS:
        image = QImage(60, 42, QImage.Format.Format_RGB32)
        image.fill(QColor(GENERATOR.REVIEW_FELT))
        painter = QPainter(image)
        painter.drawPixmap(QPointF(0, 0), deck.card(suit, 7))
        painter.drawPixmap(QPointF(16, 0), deck.card(suit, 9))
        painter.end()
        stock = GENERATOR._colour(palette, "face", suit)  # noqa: SLF001
        # Between the corner pip and the lower corner. The covered card's own pip may only add contrast.
        for y in range(28, 37):
            assert max(contrast_ratio(image.pixelColor(x, y).name(), stock) for x in range(15, 18)) >= 3, (suit, y)


def test_only_prism_has_cut_corners_and_its_back_matches() -> None:
    """The point is inside a rounded corner and outside a cut one."""
    for pack, cut in (("orbit_4c", False), ("prism_4c", True), ("pop_4c", False)):
        source = _source(pack)
        for svg in (GENERATOR._card_svg(source, "s", "a"), GENERATOR._back_svg(source)):  # noqa: SLF001
            image = _render(svg)
            for x, y in ((7, 7), (132, 7), (7, 182), (132, 182)):
                assert (image.pixelColor(x, y).alpha() == 0) == cut, (pack, x, y)


def test_each_burst_has_its_own_shape() -> None:
    bursts = _source("pop_4c")["bursts"]
    assert len({burst["path"] for burst in bursts.values()}) == 4


@pytest.mark.parametrize("pack", PACKS)
def test_the_back_reads_the_same_upside_down(graphics: Path, pack: str) -> None:
    upright = _render((graphics / "cards" / "backs" / f"{pack}.svg").read_bytes())
    turned = upright.mirrored(True, True)
    for y in range(190):
        for x in range(140):
            one, other = upright.pixelColor(x, y).getRgb(), turned.pixelColor(x, y).getRgb()
            assert max(abs(a - b) for a, b in zip(one, other, strict=True)) <= 8, (x, y)


@pytest.mark.parametrize("pack", PACKS)
def test_the_artwork_is_self_contained_and_light(graphics: Path, pack: str) -> None:
    faces = list((graphics / "cards" / pack).glob("*.svg"))
    for path in [*faces, graphics / "cards" / "backs" / f"{pack}.svg"]:
        text = path.read_text(encoding="utf-8")
        assert set(re.findall(r"<([a-zA-Z]+)", text)) <= {"svg", "rect", "g", "path"}
        # The loader removes the group up to its first closing tag, so it must not hold another group.
        assert all("<g" not in group for group in re.findall(r'<g id="fpdb-detail">(.*?)</g>', text, re.DOTALL))
    # Stars and halftone dots are one path each, not one element per dot.
    assert all(len(re.findall(r"<[a-zA-Z]", face.read_text(encoding="utf-8"))) <= 16 for face in faces)


@pytest.mark.parametrize("pack", PACKS)
def test_the_committed_proof_is_what_the_source_draws(tmp_path: Path, pack: str) -> None:
    proof = tmp_path / "review.svg"
    source = str(SOURCES / f"{pack}.json")
    assert GENERATOR.main([source, "--output", str(tmp_path / "pack"), "--proof-review", str(proof)]) == 0
    assert proof.read_bytes() == (PROOFS / f"{pack}-review.svg").read_bytes()
    image = _render(proof.read_bytes(), 1160, 340)
    ace = _render((tmp_path / "pack" / "s_a.svg").read_bytes())
    # The stock, the rank, the corner pip and the lower pip of the first card, at its place in the proof.
    for x, y in ((66, 90), (18, 60), (34, 100), (99, 150)):
        assert image.pixelColor(16 + x, 16 + y) == ace.pixelColor(x, y), (x, y)


@pytest.mark.parametrize(
    ("pack", "change", "message"),
    [
        ("prism_4c", {"lights": {}}, "lights mapping mismatch"),
        ("pop_4c", {"shades": {}}, "shades are not drawn"),
        ("orbit_4c", {"cropped_suits": {}}, "cropped_suits are not drawn"),
        ("pop_4c", {"bursts": None}, "bursts mapping mismatch"),
    ],
)
def test_a_source_the_layout_cannot_draw_is_rejected(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], pack: str, change: dict, message: str
) -> None:
    manifest = tmp_path / "source.json"
    manifest.write_text(json.dumps({**_source(pack), **change}), encoding="utf-8")
    assert GENERATOR.main([str(manifest), "--output", str(tmp_path / "pack")]) == 1
    assert message in capsys.readouterr().err
