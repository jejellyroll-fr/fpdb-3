"""The vertical rules every assembled report shares: the bar, then the results (#1086).

A report is a filter sidebar on the left and a results pane on the right, and that
pane always stacks the same way: the applied-filter bar on top, whatever controls the
report adds of its own, and the results at the bottom. Those rules were written eight
times and were wrong seven times: the bar was added without a stretch factor, so the
box layout handed it every spare pixel and a band of blank space opened between the
last chip row and the table or the canvas (#1084).

The rules are here now, and each report says what it puts in the stack instead of how
the stack is weighted:

* the bar stays at its content height, however tall the window gets;
* a control of the report (the ICM checkbox, a page header) sits below the bar and
  keeps its own height too;
* the results are the bottom of the stack and take every pixel left over.

Only the geometry is shared. Which query fills the results, when a filter counts as
applied and where the rows come from stay in each report.

When a pane inherits Qt's vertical spacing (``spacing() == -1``), the report stack
uses the current filter-density metric as an explicit gap. That keeps the measured gap
the same as its pixel contract under styles that resolve spacing per control pair.
Theme changes cannot alter that explicit gap; changing filter density recomputes it.
Zero and positive spacings chosen by a report remain explicit overrides.
"""

from __future__ import annotations

from PySide6.QtWidgets import QSizePolicy, QSpacerItem, QVBoxLayout, QWidget

__all__ = ["BAR_STRETCH", "RESULTS_STRETCH", "ReportLayout"]

# The bar and the controls of a report answer for their own content height, and a
# vertical box layout gives its spare room to the items with the largest stretch
# factor. Zero for them keeps the bar at the height of its chips; one for the results
# sends the growth where the reader is looking (#1084).
BAR_STRETCH = 0
RESULTS_STRETCH = 1


class ReportLayout:
    """The stack of a report's results pane: the applied-filter bar above the results.

    Built on the pane widget itself, so a report keeps whatever margins and spacing it
    already chose for its pane: those belong to the tab, not to the shared rules.

    The bar and the results stay reachable as ``chips_bar`` and ``results`` so a test
    can measure the gap between them without knowing how the report is assembled.

    A pane with no results -- before the first load, and after a load that matched nothing
    -- keeps a filler at the bottom of the stack instead. Without it the bar, whose size
    policy lets it answer for its chips, becomes the only item that can absorb the height,
    and an empty report shows a band of blank space above its message: the same defect as
    #1084, in the state nobody screenshots.
    """

    def __init__(self, pane: QWidget, chips_bar: QWidget) -> None:
        layout = pane.layout()
        if not isinstance(layout, QVBoxLayout):
            raise TypeError(f"{pane.objectName() or type(pane).__name__} needs a vertical layout to stack a report")
        self._layout = layout
        self._chips_bar = chips_bar
        self._results: QWidget | None = None
        self._filler: QSpacerItem | None = None
        self._uses_density_spacing = layout.spacing() < 0
        self.refresh_density_spacing()
        quick_filters = getattr(chips_bar, "quick_filters", None)
        if quick_filters is not None:
            layout.addWidget(quick_filters, BAR_STRETCH)
        layout.addWidget(chips_bar, BAR_STRETCH)
        self._hold_the_growth()

    @property
    def chips_bar(self) -> QWidget:
        """The applied-filter bar, the first widget of the stack."""
        return self._chips_bar

    @property
    def results(self) -> QWidget | None:
        """The widget that takes the growth, or ``None`` before the first load."""
        return self._results

    @property
    def spacing(self) -> int:
        """The explicit gap the layout promises between adjacent stack items."""
        return self._layout.spacing()

    def refresh_density_spacing(self, density: str | None = None) -> None:
        """Resolve inherited spacing from density; leave every report override intact.

        Called at construction and when the user changes density. A stylesheet change
        cannot alter the explicit pixel gap; the layout stores the density-derived value.
        """
        if not self._uses_density_spacing:
            return
        from fpdb_3_legacy.filter_density import metrics_for

        if density is None:
            from fpdb_3_legacy.ThemeManager import ThemeManager

            density = ThemeManager().get_filter_density()
        self._layout.setSpacing(metrics_for(density).spacing)

    def add_control(self, widget: QWidget) -> None:
        """Put a control of this report between the bar and the results.

        It is inserted before the results rather than appended, so a control added
        after a load still lands above them: the results stay the last item, which is
        what lets them take the growth.
        """
        position = self._layout.count() if self._results is None else self._layout.indexOf(self._results)
        self._layout.insertWidget(position, widget, BAR_STRETCH)

    def set_results(self, widget: QWidget | None) -> None:
        """Make ``widget`` the results: the bottom of the stack, taking the growth.

        Replacing them is routine -- a graph drops its canvas before plotting the next
        one, a report swaps a table for a message -- so the previous widget is only
        detached from the layout. Its owner decides whether it is hidden or destroyed.
        Passing ``None`` leaves the filler to hold the height instead.
        """
        if widget is self._results:
            return
        if self._results is not None:
            self._layout.removeWidget(self._results)
        self._results = widget
        if widget is None:
            self._hold_the_growth()
            return
        self._release_the_growth()
        self._layout.addWidget(widget, RESULTS_STRETCH)
        # Being the results is being visible. Qt shows a child when the layout reparents it,
        # and not when the pane was already its parent: a results widget left with the hidden
        # flag it was built with leaves the bar alone in the stack, taking the growth the
        # results should have (#1084). A report that wants the pane empty passes None.
        widget.show()

    def _hold_the_growth(self) -> None:
        """Keep a filler at the bottom of the stack, so the bar cannot grow into it.

        The stretch factor, not the expanding policy, is what settles it: the bar's own
        policy lets it grow to wrap its chips, and a box layout with no stretched item
        shares the spare height between every item that will take some -- half the pane
        each, which is how an empty report came to show 391px of chips bar.
        """
        if self._filler is None:
            self._filler = QSpacerItem(0, 0, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding)
            self._layout.addItem(self._filler)
            self._layout.setStretch(self._layout.count() - 1, RESULTS_STRETCH)

    def _release_the_growth(self) -> None:
        """Drop the filler: the results are what takes the height now."""
        if self._filler is not None:
            self._layout.removeItem(self._filler)
            self._filler = None
