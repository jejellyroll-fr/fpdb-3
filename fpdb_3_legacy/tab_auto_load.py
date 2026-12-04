"""Load an analysis tab when it is shown, instead of waiting for Refresh (#943).

The graph, session and tournament-stats tabs opened empty and waited for their
Refresh button, although their filters already held a hero and a selection.
Each now loads itself the first time it is shown, and again when it is shown
after an import has stored hands -- the invalidation the Hand Viewer already
follows (#917): the main window calls ``mark_stale`` on every open tab after an
import, then ``refresh_if_stale`` on the visible one, and ``refresh_if_stale``
again on whichever tab becomes current.

What stays the user's:

* Refresh is still the manual action, and a filter edit queries nothing by
  itself: only a first show or an import makes a tab stale.
* A tab whose data is current is not reloaded by switching back to it.
* A load the user did not ask for raises no "No data to display" popup: with no
  hero, or no hands, the tab keeps its own empty view and the reason is logged
  (:func:`gui_empty_state.automatic_load`). The tabs check the hero before any
  query, so none is run without one.

The load waits for the next turn of the event loop, so the tab paints before the
query starts, and it is skipped -- left stale -- if the tab was switched away in
between. It runs as interactive work (#918), so an import in progress pauses at
its next file boundary.

After an idea of thecrawler1's fork (``automatic_loading.py``).
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QWidget

from fpdb_3_legacy import gui_empty_state
from fpdb_3_legacy.loggingFpdb import get_logger
from fpdb_3_legacy.work_priority import interactive_work

log = get_logger("tab_auto_load")


class TabAutoLoad:
    """The stale flag of one tab and the deferred load that clears it."""

    def __init__(self, page: QWidget, load: Callable[[], object], name: str) -> None:
        self._page = page
        self._load = load
        self._name = name
        self.stale = True  # never loaded: the first show loads it
        self._scheduled = False

    def mark_stale(self) -> None:
        """Load again the next time the tab is shown: hands were stored, or a query failed.

        A tab whose query answers later, on a worker, calls it when that query
        fails: the load had already returned, so it could not tell.
        """
        self.stale = True

    def refresh_if_stale(self) -> bool:
        """Schedule a load if the tab is stale; True when one was scheduled."""
        if not self.stale or self._scheduled:
            return False
        self._scheduled = True
        # The page as context: a tab closed before the timer fires is not loaded.
        QTimer.singleShot(0, self._page, self.load_now)
        return True

    def load_now(self) -> None:
        """Run the tab's Refresh, unless it was hidden or loaded meanwhile."""
        self._scheduled = False
        if not self.stale or not self._page.isVisible():
            return
        self.stale = False
        try:
            with interactive_work(f"tab-auto-load:{self._name}"), gui_empty_state.automatic_load(self._page):
                self._load()
        except Exception:  # noqa: BLE001 # pylint: disable=broad-exception-caught  # retried on the next show, not raised into Qt
            self.stale = True
            log.exception("Automatic load of %s failed", self._name)
        finally:
            end_read_transaction = getattr(getattr(self._page, "filters", None), "end_read_transaction", None)
            if callable(end_read_transaction):
                end_read_transaction()


class AutoLoadedTab:
    """The two calls the main window makes on a tab after an import and on activation."""

    _auto_load: TabAutoLoad

    def mark_stale(self) -> None:
        """Stored hands changed: load again the next time this tab is shown."""
        self._auto_load.mark_stale()

    def refresh_if_stale(self) -> bool:
        """Load this tab if it has never been loaded or an import made it stale."""
        return self._auto_load.refresh_if_stale()
