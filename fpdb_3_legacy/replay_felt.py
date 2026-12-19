"""The playable felt contour of the replayer table, explicit and shape-aware (#1110).

The replayer paints two kinds of table. The built-in table draws its felt as an
ellipse inset from the table frame; a skin stretches its felt artwork over the
whole table rectangle, and that artwork may be a stadium (a rectangle with
semicircular ends) rather than an ellipse. Seat and chip geometry has to follow
the contour that is actually visible, so the contour is carried explicitly
(:class:`FeltContour`) instead of being implied by one fixed ellipse.

This module holds no poker logic and no Qt widgets: it maps normalized seat
anchors onto a contour and tests whether a point or rectangle lies inside one.
It deliberately does not import the replayer module, so the replayer can import
it without a cycle.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF

ELLIPSE = "ellipse"
STADIUM = "stadium"
SHAPES = (ELLIPSE, STADIUM)


@dataclass(frozen=True)
class FeltContour:
    """The visible playable region: a bounding rectangle and a shape.

    ``shape`` is ``"ellipse"`` for the built-in felt and for elliptical skin
    artwork, or ``"stadium"`` for skin artwork with semicircular ends. ``rect``
    is the contour's bounding box in canvas coordinates.
    """

    rect: QRectF
    shape: str = ELLIPSE

    def __post_init__(self) -> None:
        if self.shape not in SHAPES:
            raise ValueError(f"unknown felt contour shape {self.shape!r}, expected one of {SHAPES}")

    def contains_point(self, point: QPointF) -> bool:
        """Whether *point* lies inside the contour."""
        if self.rect.isEmpty():
            return False
        center = self.rect.center()
        dx = point.x() - center.x()
        dy = point.y() - center.y()
        if self.shape == STADIUM:
            return self._stadium_contains(dx, dy)
        a = self.rect.width() / 2
        b = self.rect.height() / 2
        if a <= 0 or b <= 0:
            return False
        return (dx / a) ** 2 + (dy / b) ** 2 <= 1.0

    def contains_rect(self, rect: QRectF) -> bool:
        """Whether every corner of *rect* lies inside the contour."""
        return all(
            self.contains_point(corner)
            for corner in (rect.topLeft(), rect.topRight(), rect.bottomLeft(), rect.bottomRight())
        )

    def ring_point(self, anchor_x: float, anchor_y: float, rx: float, ry: float) -> QPointF:
        """The seat-ring point for a normalized anchor on this contour.

        For an ellipse this is the classic ``center + (anchor_x*rx, anchor_y*ry)``
        the replayer has always used, so the built-in ring is reproduced exactly.
        For a stadium the anchor direction is cast onto the stadium boundary and
        the seat sits the same fraction of the way out as ``(rx, ry)`` represent
        of the inscribed ellipse, so seats follow the straight edges and rounded
        ends of stadium artwork instead of floating off them.
        """
        center = self.rect.center()
        if self.shape == STADIUM:
            fraction = self._ring_fraction(anchor_x, anchor_y, rx, ry)
            distance = self._stadium_boundary_distance(anchor_x, anchor_y)
            length = math.hypot(anchor_x, anchor_y)
            if length == 0 or distance <= 0:
                return QPointF(center)
            return QPointF(
                center.x() + anchor_x / length * distance * fraction,
                center.y() + anchor_y / length * distance * fraction,
            )
        return QPointF(center.x() + anchor_x * rx, center.y() + anchor_y * ry)

    # -- stadium internals ---------------------------------------------------------------------

    def _stadium_radius(self) -> float:
        """The corner radius of the stadium: half the shorter side (rounded ends)."""
        return min(self.rect.width(), self.rect.height()) / 2

    def _stadium_contains(self, dx: float, dy: float) -> bool:
        """Whether the offset (dx, dy) from the centre lies inside the stadium.

        A stadium is the set of points within ``r`` of a central spine segment, so
        the point is clamped onto the spine and the remaining distance measured.
        """
        r = self._stadium_radius()
        half_spine = max(0.0, self.rect.width() / 2 - r)
        spine_x = max(-half_spine, min(dx, half_spine))
        return math.hypot(dx - spine_x, dy) <= r

    def _stadium_boundary_distance(self, anchor_x: float, anchor_y: float) -> float:
        """The distance from the centre to the stadium boundary along the anchor."""
        length = math.hypot(anchor_x, anchor_y)
        if length == 0:
            return 0.0
        dx, dy = anchor_x / length, anchor_y / length
        # The stadium is convex, so a ray from the centre crosses it once: bisect.
        lo, hi = 0.0, math.hypot(self.rect.width(), self.rect.height())
        for _ in range(48):
            mid = (lo + hi) / 2
            if self._stadium_contains(dx * mid, dy * mid):
                lo = mid
            else:
                hi = mid
        return lo

    def _ring_fraction(self, anchor_x: float, anchor_y: float, rx: float, ry: float) -> float:
        """How far out ``(rx, ry)`` sit, as a fraction of the inscribed ellipse.

        Clamped to [0, 1] so a ring meant for the ellipse never pushes a seat past
        the stadium boundary.
        """
        half_w = self.rect.width() / 2
        half_h = self.rect.height() / 2
        denom = math.hypot(anchor_x * half_w, anchor_y * half_h)
        if denom == 0:
            return 0.0
        return max(0.0, min(1.0, math.hypot(anchor_x * rx, anchor_y * ry) / denom))
