"""Tests for issue #1185: physical-resolution rendering and the bounded HiDPI cache.

Deck used to rasterize a whole set at construction, at logical size only, with
no device pixel ratio: on fractional and Retina screens the 70x90 replay and
30x42 viewer pixmaps were upscaled and blurried. These tests pin the fixed
behavior: the deck accepts a logical size and a DPR, renders at the physical
size with the DPR recorded, serves faces and backs on demand through a bounded
cache keyed by asset identity/revision, kind, size, DPR and presentation,
invalidates on screen/deck change, and keeps QPixmap work on the GUI thread.
"""

from __future__ import annotations

import time
import types
from pathlib import Path

import pytest
from PySide6.QtCore import QRectF, Qt, QThread
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from fpdb_3_legacy import Deck

pytestmark = pytest.mark.qt

REPO_GFX = Path(__file__).resolve().parents[2] / "gfx"


def _config() -> types.SimpleNamespace:
    return types.SimpleNamespace(graphics_path=str(REPO_GFX))


@pytest.fixture(autouse=True)
def _clean_cache():
    if hasattr(Deck, "clear_cache"):
        Deck.clear_cache()
    yield
    if hasattr(Deck, "clear_cache"):
        Deck.clear_cache()


def _reference_physical(svg_path: Path, logical_w: int, logical_h: int, dpr: float) -> QPixmap:
    """Independent golden render at physical resolution (logical size x DPR).

    Paints in LOGICAL coordinates on a DPR-tagged pixmap -- the correct
    path, since a painter opened on a DPR-tagged pixmap already scales --
    with its own inline aspect-fit math, so a renderer that passes
    physical-size bounds (applying the DPR twice) cannot match it. The
    path-independent check is TestLogicalCoordinates, which asserts
    hardcoded pixel positions (#1185 review).
    """
    renderer = QSvgRenderer(str(svg_path))
    physical_w = max(1, round(logical_w * dpr))
    physical_h = max(1, round(logical_h * dpr))
    pm = QPixmap(physical_w, physical_h)
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.GlobalColor.transparent)
    view_box = renderer.viewBoxF()
    if view_box.isEmpty():
        size = renderer.defaultSize()
        content_w, content_h = size.width(), size.height()
    else:
        content_w, content_h = view_box.width(), view_box.height()
    scale = min(logical_w / content_w, logical_h / content_h)
    fitted_w, fitted_h = content_w * scale, content_h * scale
    target = QRectF((logical_w - fitted_w) / 2, (logical_h - fitted_h) / 2, fitted_w, fitted_h)
    painter = QPainter(pm)
    try:
        renderer.render(painter, target)
    finally:
        painter.end()
    return pm


class TestPhysicalResolution:
    @pytest.mark.parametrize("dpr", [1.0, 1.5, 2.0, 3.0])
    def test_renders_at_physical_size_with_dpr_recorded(self, qapp, dpr) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        deck = Deck.Deck(_config(), deck_type="simple", width=70, height=90, dpr=dpr)
        pm = deck.card("s", 14)
        assert pm.devicePixelRatio() == pytest.approx(dpr)
        assert (pm.width(), pm.height()) == (round(70 * dpr), round(90 * dpr))
        independent = pm.deviceIndependentSize()
        assert independent.width() == pytest.approx(70)
        assert independent.height() == pytest.approx(90)
        assert deck.dpr == pytest.approx(dpr)

    @pytest.mark.parametrize("dpr", [1.0, 1.5, 2.0, 3.0])
    def test_matches_direct_physical_svg_render(self, qapp, dpr) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        deck = Deck.Deck(_config(), deck_type="simple", width=70, height=90, dpr=dpr)
        reference = _reference_physical(REPO_GFX / "cards" / "simple" / "s_a.svg", 70, 90, dpr)
        assert deck.card("s", 14).toImage() == reference.toImage()

    @pytest.mark.parametrize("dpr", [1.0, 2.0, 3.0])
    def test_back_renders_at_physical_size_too(self, qapp, dpr) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        deck = Deck.Deck(_config(), deck_type="simple", card_back="back04", width=70, height=90, dpr=dpr)
        back = deck.back()
        assert back.devicePixelRatio() == pytest.approx(dpr)
        assert (back.width(), back.height()) == (round(70 * dpr), round(90 * dpr))
        reference = _reference_physical(REPO_GFX / "cards" / "backs" / "back04.svg", 70, 90, dpr)
        assert back.toImage() == reference.toImage()

    def test_retina_sharpness_loss_reproduced_and_fixed(self, qapp) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        # What a 1x pixmap looks like when a Retina (DPR 2) context upscales it:
        direct = _reference_physical(REPO_GFX / "cards" / "simple" / "s_a.svg", 70, 90, 2.0)
        one_x = Deck.Deck(_config(), deck_type="simple", width=70, height=90, dpr=1.0).card("s", 14)
        upscaled = QPixmap(140, 180)
        upscaled.setDevicePixelRatio(2.0)
        upscaled.fill(Qt.GlobalColor.transparent)
        painter = QPainter(upscaled)
        painter.drawPixmap(QRectF(0, 0, 70, 90).toRect(), one_x)
        painter.end()
        assert upscaled.toImage() != direct.toImage()  # the 1x upscale really loses sharpness
        two_x = Deck.Deck(_config(), deck_type="simple", width=70, height=90, dpr=2.0).card("s", 14)
        assert two_x.toImage() == direct.toImage()  # the DPR-aware render is pixel-exact


class TestOnDemandCache:
    def test_construction_renders_nothing(self, qapp) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        deck = Deck.Deck(_config(), deck_type="simple", width=70, height=90, dpr=2.0)
        assert deck is not None
        stats = Deck.cache_stats()
        assert stats["entries"] == 0
        assert stats["misses"] == 0

    def test_repeated_seeks_hit_the_cache(self, qapp) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        deck = Deck.Deck(_config(), deck_type="simple", width=70, height=90, dpr=2.0)
        first = deck.card("s", 14)
        stats = Deck.cache_stats()
        assert stats["misses"] == 1
        for _ in range(5):  # repeated seeks re-draw the same cards
            assert deck.card("s", 14) is first
        stats = Deck.cache_stats()
        assert stats["misses"] == 1
        assert stats["hits"] == 5

    def test_cache_is_shared_by_asset_identity_across_decks(self, qapp) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        first = Deck.Deck(_config(), deck_type="simple", width=70, height=90, dpr=2.0)
        second = Deck.Deck(_config(), deck_type="simple", width=70, height=90, dpr=2.0)
        assert second.card("s", 14) is first.card("s", 14)
        assert Deck.cache_stats()["misses"] == 1

    def test_cache_never_serves_a_lower_dpr_entry(self, qapp) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        one_x = Deck.Deck(_config(), deck_type="simple", width=70, height=90, dpr=1.0).card("s", 14)
        two_x = Deck.Deck(_config(), deck_type="simple", width=70, height=90, dpr=2.0).card("s", 14)
        assert two_x is not one_x  # no upscaled 1x serving
        assert two_x.devicePixelRatio() == pytest.approx(2.0)
        assert (two_x.width(), two_x.height()) == (140, 180)
        assert Deck.cache_stats()["entries"] == 2

    def test_deck_change_uses_distinct_entries(self, qapp) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        simple = Deck.Deck(_config(), deck_type="simple", width=70, height=90, dpr=1.0).card("s", 14)
        goodall = Deck.Deck(_config(), deck_type="goodall", width=70, height=90, dpr=1.0).card("s", 14)
        assert goodall is not simple
        assert Deck.cache_stats()["entries"] == 2
        Deck.clear_cache()
        assert Deck.cache_stats()["entries"] == 0

    def test_set_device_pixel_ratio_invalidates(self, qapp) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        deck = Deck.Deck(_config(), deck_type="simple", width=70, height=90, dpr=1.0)
        one_x = deck.card("s", 14)
        deck.set_device_pixel_ratio(2.0)
        assert deck.dpr == pytest.approx(2.0)
        two_x = deck.card("s", 14)
        assert two_x is not one_x
        assert two_x.devicePixelRatio() == pytest.approx(2.0)
        assert (two_x.width(), two_x.height()) == (140, 180)

    def test_screen_change_auto_syncs_unless_pinned(self, qapp, monkeypatch) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        monkeypatch.setattr(Deck, "_current_screen_dpr", lambda: 2.0)
        deck = Deck.Deck(_config(), deck_type="simple", width=70, height=90)  # not pinned: follows the screen
        assert deck.dpr == pytest.approx(2.0)
        first = deck.card("s", 14)
        assert first.devicePixelRatio() == pytest.approx(2.0)
        monkeypatch.setattr(Deck, "_current_screen_dpr", lambda: 3.0)
        second = deck.card("s", 14)  # the screen changed: re-render, don't upscale
        assert second is not first
        assert second.devicePixelRatio() == pytest.approx(3.0)
        pinned = Deck.Deck(_config(), deck_type="simple", width=70, height=90, dpr=1.0)
        assert pinned.card("s", 14).devicePixelRatio() == pytest.approx(1.0)  # explicit DPR wins

    def test_cache_bounded_under_resize_stress(self, qapp) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        largest_entry = 0
        for width in range(24, 400, 8):  # resize stress: many logical sizes at DPR 2
            height = round(width * 90 / 70)
            Deck.Deck(_config(), deck_type="simple", width=width, height=height, dpr=2.0).card("s", 14)
            largest_entry = max(largest_entry, round(width * 2) * round(height * 2) * 4)
        stats = Deck.cache_stats()
        assert stats["bytes"] <= Deck.MAX_CACHE_BYTES
        assert stats["evictions"] > 0
        assert 0 < stats["entries"]
        # the high-water mark may transiently exceed the bound by one entry
        assert stats["high_water_bytes"] <= Deck.MAX_CACHE_BYTES + largest_entry

    def test_qpixmap_work_stays_on_the_gui_thread(self, qapp, monkeypatch) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        calls = []
        real_guard = Deck._require_gui_thread

        def spy() -> None:
            calls.append(QThread.currentThread())
            real_guard()

        monkeypatch.setattr(Deck, "_require_gui_thread", spy)
        deck = Deck.Deck(_config(), deck_type="simple", width=70, height=90, dpr=1.0)
        deck.card("s", 14)
        deck.back()
        assert len(calls) >= 2
        assert all(thread is QThread.currentThread() for thread in calls)
        errors: list[str] = []

        class _Worker(QThread):
            def run(self) -> None:
                try:
                    Deck._require_gui_thread()
                except RuntimeError as exc:
                    errors.append(str(exc))

        worker = _Worker()
        worker.start()
        assert worker.wait(5000)
        assert errors and "GUI thread" in errors[0]


class TestTimingAndMemoryReport:
    def test_cold_warm_timing_and_peak_memory(self, qapp, capsys) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        deck = Deck.Deck(_config(), deck_type="simple", width=70, height=90, dpr=2.0)
        start = time.perf_counter()
        cold = deck.get_all_card_images()
        cold_ms = (time.perf_counter() - start) * 1000
        cold_stats = Deck.cache_stats()
        start = time.perf_counter()
        warm = deck.get_all_card_images()  # repeated seek over the whole set
        warm_ms = (time.perf_counter() - start) * 1000
        warm_stats = Deck.cache_stats()
        assert warm["s"][14] is cold["s"][14]  # warm pass rendered nothing new
        assert warm_stats["misses"] == cold_stats["misses"]
        assert warm_stats["hits"] > cold_stats["hits"]
        assert warm_stats["bytes"] <= Deck.MAX_CACHE_BYTES
        print(
            f"\n#1185 report: cold={cold_ms:.1f}ms warm={warm_ms:.1f}ms "
            f"entries={warm_stats['entries']} bytes={warm_stats['bytes']} "
            f"peak={warm_stats['high_water_bytes']} hits={warm_stats['hits']} misses={warm_stats['misses']}"
        )
        captured = capsys.readouterr()
        assert "#1185 report" in captured.out


def _near(pixel: QColor, hex_color: str, tol: int = 40) -> bool:
    """Whether a pixel is within ``tol`` per channel of the colour."""
    target = QColor(hex_color)
    return (
        abs(pixel.red() - target.red()) <= tol
        and abs(pixel.green() - target.green()) <= tol
        and abs(pixel.blue() - target.blue()) <= tol
    )


class TestLogicalCoordinates:
    """Regression for the HiDPI review: a painter opened on a DPR-tagged
    pixmap already scales by the DPR, so every render target must be
    logical. A physical-size target applies the DPR twice: the artwork is
    zoomed and clipped, which size-only assertions cannot see.
    """

    #: Left half red, right half blue, green stripe along the bottom edge.
    MARKER_SVG = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="70" height="90" viewBox="0 0 70 90">'
        '<rect x="0" y="0" width="35" height="90" fill="#ff0000"/>'
        '<rect x="35" y="0" width="35" height="90" fill="#0000ff"/>'
        '<rect x="0" y="80" width="70" height="10" fill="#00ff00"/>'
        "</svg>"
    )

    FACE_TOKENS = ("2", "3", "4", "5", "6", "7", "8", "9", "10", "j", "q", "k", "a")

    @pytest.fixture
    def marker_gfx(self, tmp_path) -> Path:
        cards = tmp_path / "gfx" / "cards"
        deck_dir = cards / "marker"
        deck_dir.mkdir(parents=True)
        for suit in ("s", "h", "d", "c"):
            for token in self.FACE_TOKENS:
                (deck_dir / f"{suit}_{token}.svg").write_text(self.MARKER_SVG, encoding="utf-8")
        backs = cards / "backs"
        backs.mkdir()
        (backs / "back04.svg").write_text(self.MARKER_SVG, encoding="utf-8")
        return tmp_path / "gfx"

    @pytest.mark.parametrize("dpr", [1.0, 2.0, 3.0])
    def test_face_renders_once_at_logical_scale(self, qapp, marker_gfx, dpr) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        deck = Deck.Deck(
            types.SimpleNamespace(graphics_path=str(marker_gfx)), deck_type="marker", width=70, height=90, dpr=dpr
        )
        pm = deck.card("s", 14)
        assert (pm.width(), pm.height()) == (round(70 * dpr), round(90 * dpr))
        img = pm.toImage()
        w, h = img.width(), img.height()
        # the artwork is not zoomed by the DPR: the halves stay halves
        assert _near(img.pixelColor(w // 4, h // 2), "#ff0000")
        assert _near(img.pixelColor(3 * w // 4, h // 2), "#0000ff")
        # and not clipped: the bottom stripe survives to the last rows
        assert _near(img.pixelColor(w // 2, h - max(1, round(5 * dpr))), "#00ff00")

    def test_placeholders_paint_in_logical_coordinates(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        # no artwork at all: both explicit placeholders are used
        deck = Deck.Deck(types.SimpleNamespace(graphics_path=str(tmp_path / "gfx")), width=30, height=42, dpr=2.0)
        assert deck.deck_type == Deck.PLACEHOLDER_DECK_TYPE
        face = deck.card("s", 14)
        assert (face.width(), face.height()) == (60, 84)
        assert face.devicePixelRatio() == pytest.approx(2.0)
        img = face.toImage()
        # the frame is drawn in logical coordinates: its edges sit at
        # logical x=1 and x=28, i.e. physical 2 and 56 at DPR 2
        assert _near(img.pixelColor(2, 42), "#e8e8e8")
        assert _near(img.pixelColor(56, 42), "#e8e8e8")
        back = deck.back()
        assert (back.width(), back.height()) == (60, 84)
        img = back.toImage()
        # the face-down frame: logical x=2 and x=27 -> physical 4 and 54
        assert _near(img.pixelColor(4, 42), "#9db8d2")
        assert _near(img.pixelColor(54, 42), "#9db8d2")
