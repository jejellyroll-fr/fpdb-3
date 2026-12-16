"""Filter sidebar density: how much room controls take, apart from the theme (#951).

Qt-free. The heights are logical pixels, never physical ones, and the text size
preference (#946) scales them with everything else.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final

__all__ = [
    "DEFAULT_DENSITY",
    "DENSITIES",
    "DensityMetrics",
    "metrics_for",
    "normalize_density",
]

COMPACT: Final = "compact"
STANDARD: Final = "standard"
COMFORTABLE: Final = "comfortable"
DENSITIES: Final[tuple[str, ...]] = (COMPACT, STANDARD, COMFORTABLE)
DEFAULT_DENSITY: Final = COMPACT


@dataclass(frozen=True)
class DensityMetrics:
    control_height: int  # combo boxes, date and spin boxes, line edits
    control_padding: str  # CSS "vertical horizontal"
    row_padding: str  # check boxes and radio buttons
    button_height: int  # secondary buttons inside the sidebar
    item_height: int  # rows of a combo's popup list
    spacing: int  # between the sidebar's rows
    margin: int  # around the sidebar content
    label_width: int  # the label column of a criterion's row (#1088)


# The row gaps (#1088) sit inside the 6..8 logical pixel band the issue asks for at
# the default density; the label column is wide enough for "Currencies:" at 11px bold,
# so a criterion's name is read, not guessed. Comfortable keeps its own rhythm: it is
# the density a reader picks when they want the room.
_METRICS: Final[dict[str, DensityMetrics]] = {
    COMPACT: DensityMetrics(28, "2px 6px", "1px 4px", 22, 26, 6, 6, 88),
    STANDARD: DensityMetrics(32, "4px 8px", "3px 6px", 26, 30, 7, 8, 96),
    COMFORTABLE: DensityMetrics(36, "6px 10px", "5px 8px", 30, 34, 10, 10, 104),
}


def normalize_density(value: Any) -> str:
    """A stored or chosen density as one of :data:`DENSITIES`, else the default."""
    return value if isinstance(value, str) and value in _METRICS else DEFAULT_DENSITY


def metrics_for(density: Any) -> DensityMetrics:
    return _METRICS[normalize_density(density)]
