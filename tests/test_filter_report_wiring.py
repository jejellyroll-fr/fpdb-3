"""Every report that shows the shared filters wires the sticky footer, chips and presets (#951)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent / "fpdb_3_legacy"

# report -> the button that loads it (1 or 2), as passed to create_active_bar
REPORTS = {
    "GuiGraphViewer.py": 1,
    "GuiSessionViewer.py": 1,
    "GuiHandViewer.py": 1,
    "GuiTourneyGraphViewer.py": 1,
    "GuiOpponentsReport.py": 2,
    "GuiTourHandViewer.py": 1,
    "GuiTourneyPlayerStats.py": 2,
    "ring_stats/__init__.py": 2,
}


@pytest.mark.parametrize(("name", "button"), REPORTS.items())
def test_report_wires_the_shared_filter_features(name: str, button: int) -> None:
    source = (ROOT / name).read_text(encoding="utf-8")
    assert "self.filters.build_sidebar(" in source, "Apply must stay outside the scrolling filters"
    assert f"create_active_bar(apply_button={button})" in source
    assert "self.filters.mark_applied()" in source, "a load must freeze one request, chips and dates with it"
    assert "self.filters.mark_displayed(" in source, "the chips follow the results, not the click (#1087)"
    assert re.search(r'"Presets":\s*True', source)
    assert "QScrollArea()" not in source or "filterSidebar" not in source, "the sidebar scroll area is Filters' own"


def test_the_user_guide_describes_what_the_sidebar_offers() -> None:
    """The guide names the real labels, so a renamed button or menu entry fails here."""
    guide = (ROOT.parent / "docs" / "filters.md").read_text(encoding="utf-8")
    for phrase in (
        "Select visible",
        "Clear visible",
        "Reset filters",
        "Changes not applied",
        "Filter density",
        "Save current filters as",
        "filter_presets",
    ):
        assert phrase in guide, phrase
    source = "".join(p.read_text(encoding="utf-8") for p in ROOT.glob("*.py"))
    for label in ("Select visible", "Clear visible", "Reset filters", "Changes not applied", "Save current filters as"):
        assert f'"{label}' in source, f"the guide documents a label the UI no longer has: {label}"
