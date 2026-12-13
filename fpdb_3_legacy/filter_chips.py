"""What the applied filters select, as removable chips (#951). Qt-free.

A chip summarizes one criterion of the population that was actually queried;
a criterion left at its default (everything offered) has no chip.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from fpdb_3_legacy.i18n import gettext as _

__all__ = ["Chip", "period_chip", "range_chip", "selection_chip"]


@dataclass(frozen=True)
class Chip:
    criterion: str
    text: str
    tooltip: str = ""
    removable: bool = True


def selection_chip(
    criterion: str,
    title: str,
    offered: Sequence[tuple[str, str]],
    checked: set[str],
) -> Chip | None:
    """The chip of a multi-value criterion; ``offered`` is ``(id, label)`` pairs.

    Everything offered selected is the default and has no chip. Nothing selected
    is shown as such, never as All. A long selection shows a count and keeps the
    full list in the tooltip.
    """
    if not offered:
        return None
    chosen = [label for key, label in offered if key in checked]
    if len(chosen) == len(offered):
        return None
    tooltip = "\n".join(chosen) or _("Nothing selected")
    if not chosen:
        text = _("{title}: none").format(title=title)
    elif len(chosen) == 1:
        text = f"{title}: {chosen[0]}"
    else:
        text = f"{title}: " + _("{n} selected").format(n=len(chosen))
    return Chip(criterion, text, tooltip)


def period_chip(label: str, *, is_default: bool, custom_range: str | None = None) -> Chip | None:
    if is_default:
        return None
    text = custom_range or label
    return Chip("period", _("Period: {value}").format(value=text), text)


def range_chip(criterion: str, title: str, low: int, high: int, default: tuple[int, int]) -> Chip | None:
    if (low, high) == default:
        return None
    text = f"{low}" if low == high else f"{low}–{high}"
    return Chip(criterion, f"{title}: {text}", text)
