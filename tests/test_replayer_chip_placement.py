"""Clear, size-aware placement fallbacks for replay amounts."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSizeF

from fpdb_3_legacy.replayer_chip_painter import inside_ellipse, nearest_to, place_nearest_on_felt


def test_wide_amount_fallback_fits_the_felt_and_stays_with_its_owner() -> None:
    felt = QRectF(0, 0, 400, 220)
    owner = QRectF(20, 90, 40, 40)
    other = QRectF(340, 90, 40, 40)
    obstacles = (owner, other, QRectF(175, 40, 50, 140))
    size = QSizeF(112, 22)  # wider than the layout's nominal bet target

    rect = place_nearest_on_felt(
        size,
        owner.center(),
        felt,
        obstacles,
        clearance=6,
        accept=nearest_to(owner, (other,)),
    )

    assert rect is not None
    assert rect.size() == size
    assert inside_ellipse(rect, felt)
    assert all(not rect.adjusted(-6, -6, 6, 6).intersects(obstacle) for obstacle in obstacles)
    assert nearest_to(owner, (other,))(rect)


def test_amount_fallback_respects_its_bounded_search_when_no_fit_exists() -> None:
    felt = QRectF(0, 0, 80, 60)
    obstacles = (QRectF(0, 0, 80, 60),)

    assert place_nearest_on_felt(QSizeF(40, 20), QPointF(40, 30), felt, obstacles) is None
