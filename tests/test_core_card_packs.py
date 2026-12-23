"""The Core card packs shipped for #1191: Pro 4C, Solid 4C and Jumbo 4C."""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path
from types import ModuleType

import pytest
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

from fpdb_3_legacy import Deck, deck_picker

ROOT = Path(__file__).resolve().parents[1]
CARDS = ROOT / "gfx" / "cards"
SOURCES = ROOT / "tools" / "deck_sources"
PACKS = ("pro_4c", "solid_4c", "jumbo_4c")
FACES = [f"{suit}_{token}" for suit in Deck.SUITS for token, _rank in Deck.FACE_RANKS]


def _generator() -> ModuleType:
    spec = importlib.util.spec_from_file_location("generate_card_decks", ROOT / "tools" / "generate_card_decks.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


GENERATOR = _generator()


def _source(pack: str) -> dict:
    return json.loads((SOURCES / f"{pack}.json").read_text(encoding="utf-8"))


def _render(path: Path, width: int, height: int) -> QImage:
    renderer = QSvgRenderer(str(path))
    assert renderer.isValid()
    image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    renderer.render(painter, QRectF(0, 0, width, height))
    painter.end()
    return image


def _assert_same_picture(first: QImage, second: QImage) -> None:
    """Equal pixels, give or take the rounding of an antialiased edge."""
    assert first.size() == second.size()
    for y in range(first.height()):
        for x in range(first.width()):
            one, other = first.pixelColor(x, y).getRgb(), second.pixelColor(x, y).getRgb()
            assert max(abs(a - b) for a, b in zip(one, other, strict=True)) <= 8, (x, y)


def _luminance(colour: str) -> float:
    channels = [int(colour[index : index + 2], 16) / 255 for index in (1, 3, 5)]
    linear = [value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4 for value in channels]
    return sum(weight * value for weight, value in zip((0.2126, 0.7152, 0.0722), linear, strict=True))


def _contrast(first: str, second: str) -> float:
    light, dark = sorted((_luminance(first), _luminance(second)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


@pytest.mark.parametrize("pack", PACKS)
def test_the_committed_pack_is_what_its_source_generates(pack: str) -> None:
    arguments = [
        str(SOURCES / f"{pack}.json"),
        "--output",
        str(CARDS / pack),
        "--back",
        str(CARDS / "backs" / f"{pack}.svg"),
    ]
    assert GENERATOR.main([*arguments, "--check"]) == 0


def test_the_packs_and_backs_are_selectable_and_the_default_is_unchanged() -> None:
    inventory = Deck.scan_deck_inventory(CARDS)
    assert set(PACKS) <= set(inventory.decks)
    assert set(PACKS) <= set(inventory.backs)
    assert Deck.DEFAULT_DECK_TYPE == "simple"
    assert Deck.DEFAULT_CARD_BACK == "back04"
    for pack in PACKS:
        assert pack in deck_picker.DECK_NAME_MESSAGES
        assert pack in deck_picker.BACK_NAME_MESSAGES


@pytest.mark.parametrize("pack", PACKS)
def test_every_face_is_a_different_picture_at_the_viewer_size(pack: str) -> None:
    images = [_render(CARDS / pack / f"{face}.svg", 30, 42) for face in FACES]
    assert all(images[i] != images[j] for i in range(len(images)) for j in range(i))


@pytest.mark.parametrize("pack", PACKS)
def test_the_strip_left_by_an_overlap_shows_the_whole_index(tmp_path: Path, pack: str) -> None:
    """No index ink between x=63 and the 52% line, down to the end of the corner pip, for the 10 and for the T."""
    source = _source(pack)
    assert _run(tmp_path, source, "--ten-as-t") == 0
    end = 138 if pack == "jumbo_4c" else 100
    paths = [CARDS / pack / f"{face}.svg" for face in FACES]
    paths += [tmp_path / "pack" / f"{suit}_10.svg" for suit in Deck.SUITS]
    for path in paths:
        suit = path.name[0]
        image = _render(path, 140, 190)
        ground = GENERATOR._colour(source["palette"], "face", suit).lower()  # noqa: SLF001
        strip = {image.pixelColor(x, y).name() for x in range(64, 67) for y in range(6, end)}
        assert strip == {ground}, f"{path}: {strip}"


@pytest.mark.parametrize("pack", PACKS)
def test_rank_and_suit_contrast(pack: str) -> None:
    palette = _source(pack)["palette"]
    for suit in Deck.SUITS:
        face = GENERATOR._colour(palette, "face", suit)  # noqa: SLF001
        assert _contrast(GENERATOR._colour(palette, "rank", suit), face) >= 4.5  # noqa: SLF001
        assert _contrast(palette["suits"][suit], face) >= 4.5


@pytest.mark.parametrize("pack", PACKS)
def test_suits_differ_by_shape_and_not_only_by_colour(pack: str) -> None:
    shapes = _source(pack)["suits"]
    assert len({shapes[suit]["path"] for suit in Deck.SUITS}) == 4


@pytest.mark.parametrize("pack", PACKS)
def test_the_back_reads_the_same_upside_down(pack: str) -> None:
    """A back that told one way up from the other would mark the card."""
    upright = _render(CARDS / "backs" / f"{pack}.svg", 140, 190)
    turned = upright.mirrored(True, True)
    _assert_same_picture(upright, turned)


@pytest.mark.parametrize("pack", PACKS)
def test_the_artwork_is_self_contained(pack: str) -> None:
    for path in [*(CARDS / pack).glob("*.svg"), CARDS / "backs" / f"{pack}.svg"]:
        tags = set(re.findall(r"<([a-zA-Z]+)", path.read_text(encoding="utf-8")))
        assert tags <= {"svg", "rect", "g", "path"}, path


def _run(tmp_path: Path, source: dict, *extra: str) -> int:
    manifest = tmp_path / "source.json"
    manifest.write_text(json.dumps(source), encoding="utf-8")
    return GENERATOR.main([str(manifest), "--output", str(tmp_path / "pack"), *extra])


@pytest.mark.parametrize("pack", PACKS)
def test_the_vector_proof_shows_its_four_cards_in_qt(tmp_path: Path, pack: str) -> None:
    """Each card of the committed proof is the face itself, drawn where the proof puts it."""
    proof = tmp_path / "four.svg"
    assert _run(tmp_path, _source(pack), "--proof-four", str(proof)) == 0
    assert proof.read_bytes() == (ROOT / "docs" / "decks" / "proofs" / f"{pack}-four.svg").read_bytes()
    image = _render(proof, 620, 214)
    for index, face in enumerate(("s_a", "h_k", "d_q", "c_j")):
        card = _render(CARDS / pack / f"{face}.svg", 140, 190)
        _assert_same_picture(image.copy(12 + index * 152, 12, 140, 190), card)


def test_a_back_drawn_by_someone_else_is_never_replaced(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    back = tmp_path / "mine.svg"
    back.write_text("<svg/>", encoding="utf-8")
    assert _run(tmp_path, _source("pro_4c"), "--back", str(back)) == 1
    assert "refusing to overwrite a back" in capsys.readouterr().err
    assert back.read_text(encoding="utf-8") == "<svg/>"
    assert not (tmp_path / "pack").exists()


def test_the_ten_can_be_drawn_as_t_under_the_same_file_name(tmp_path: Path) -> None:
    assert _run(tmp_path, _source("jumbo_4c"), "--ten-as-t") == 0
    for face in FACES:
        same = (tmp_path / "pack" / f"{face}.svg").read_bytes() == (CARDS / "jumbo_4c" / f"{face}.svg").read_bytes()
        assert same is not face.endswith("_10")


def test_a_t_variant_records_its_choice_and_the_hash_of_the_editable_source(tmp_path: Path) -> None:
    sheet = tmp_path / "sheet.svg"
    assert _run(tmp_path, _source("jumbo_4c"), "--ten-as-t", "--sheet", str(sheet)) == 0
    variant = json.loads((tmp_path / "pack" / "generated-manifest.json").read_text(encoding="utf-8"))
    shipped = json.loads((CARDS / "jumbo_4c" / "generated-manifest.json").read_text(encoding="utf-8"))
    assert variant["source_sha256"] == shipped["source_sha256"]
    assert variant["ten"] == "T"
    assert "ten" not in shipped
    assert _source("jumbo_4c")["ten_as_t"] in sheet.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"layout": "round"}, "layout must be one of"),
        ({"courts": {}}, "courts are not drawn"),
        ({"watermarks": {}}, "watermarks are not drawn"),
        ({"back": {"border": "#FFFFFF"}}, "back is missing"),
    ],
)
def test_a_source_the_layout_cannot_draw_is_rejected(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], change: dict, message: str
) -> None:
    assert _run(tmp_path, {**_source("pro_4c"), **change}) == 1
    assert message in capsys.readouterr().err
