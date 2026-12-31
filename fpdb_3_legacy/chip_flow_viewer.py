"""Pass an exact, distinct selection to the existing Hand Viewer."""

from contextlib import suppress


def open_exact_viewer(owner, hand_ids) -> bool:
    from .GuiHandViewer import GuiHandViewer  # noqa: PLC0415

    ids = list(dict.fromkeys(hand_ids))
    threads = getattr(owner, "threads", None)
    open_viewer = getattr(owner, "tab_hand_viewer", None)
    if not ids or threads is None or not callable(open_viewer):
        return False
    notebook = getattr(owner, "nb", None)
    previous = notebook.currentWidget() if notebook is not None else None
    viewer = next((tab for tab in threads if isinstance(tab, GuiHandViewer)), None)
    if viewer is None:
        open_viewer(None)
        viewer = next((tab for tab in threads if isinstance(tab, GuiHandViewer)), None)
    if viewer is None or not viewer.reload_hands(ids, external_hand_selection=True):
        if notebook is not None and previous is not None:
            with suppress(Exception):
                notebook.setCurrentWidget(previous)
        return False
    if notebook is not None:
        with suppress(Exception):
            notebook.setCurrentWidget(viewer)
    return True
