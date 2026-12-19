"""Real-viewer harness shared by every measured revision (#976)."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path
from typing import Any
from unittest.mock import patch


def use_repo(repo: Path) -> None:
    """Put the application revision first, after the neutral tool package is loaded."""
    target = str(repo.resolve())
    while target in sys.path:
        sys.path.remove(target)
    sys.path.insert(0, target)


def make_config(repo: Path, fixture: Path, workdir: Path) -> Any:
    """Return an isolated configuration reading the supplied fixture."""
    from fpdb_3_legacy.Configuration import Config

    workdir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(repo / "HUD_config.xml", workdir / "HUD_config.xml")
    config = Config(file=str(workdir / "HUD_config.xml"))
    params = config.get_db_parameters()
    params.update(
        {
            "db-server": "sqlite",
            "db-backend": 4,
            "db-databaseName": str(fixture),
            "db-path": "",
        },
    )
    setattr(config, "get_db_parameters", lambda: params)
    return config


def open_database(config: Any) -> Any:
    from fpdb_3_legacy.Database import Database

    return Database(config)


class StubFilters:
    """The deterministic sidebar predicates; the viewers themselves stay real."""

    def __init__(self, kind: str) -> None:
        self.kind = kind
        self.dates = ("2000-01-01 00:00:00", "2100-01-01 00:00:00")
        self.certification_request_status = ""

    def registerButton1Name(self, _name: str) -> None:  # noqa: N802  # pylint: disable=invalid-name
        return None

    def registerButton1Callback(self, _callback: Any) -> None:  # noqa: N802  # pylint: disable=invalid-name
        return None

    def registerCardsCallback(self, _callback: Any) -> None:  # noqa: N802  # pylint: disable=invalid-name
        return None

    def build_sidebar(self, *_args: Any, **_kwargs: Any) -> Any:  # noqa: N802  # pylint: disable=invalid-name
        from PySide6.QtWidgets import QWidget

        return QWidget()

    def create_active_bar(self, **_kwargs: Any) -> Any:  # noqa: N802  # pylint: disable=invalid-name
        from PySide6.QtWidgets import QWidget

        return QWidget()

    def mark_applied(self) -> object:  # noqa: N802  # pylint: disable=invalid-name
        self.certification_request_status = "applied"
        return object()

    def mark_displayed(self, _request: Any) -> None:  # noqa: N802  # pylint: disable=invalid-name
        self.certification_request_status = "displayed"

    def mark_cancelled(self, _request: Any) -> None:  # noqa: N802  # pylint: disable=invalid-name
        self.certification_request_status = "cancelled"

    def mark_failed(self, _request: Any) -> None:  # noqa: N802  # pylint: disable=invalid-name
        self.certification_request_status = "failed"

    def clear_applied(self) -> None:  # noqa: N802  # pylint: disable=invalid-name
        return None

    def getDates(self) -> tuple[str, str]:  # noqa: N802  # pylint: disable=invalid-name
        return self.dates

    def get_hero_for_site(self, _sitename: str, hand: Any) -> str:
        return hand.hero

    def getCards(self) -> dict[str, Any]:  # noqa: N802  # pylint: disable=invalid-name
        return {}

    def getGames(self) -> list[Any]:  # noqa: N802  # pylint: disable=invalid-name
        return []

    def getLimits(self) -> list[Any]:  # noqa: N802  # pylint: disable=invalid-name
        return []

    def getPositions(self) -> list[Any]:  # noqa: N802  # pylint: disable=invalid-name
        return []

    def getTourneyCat(self) -> tuple[Any, ...]:  # noqa: N802  # pylint: disable=invalid-name
        return ()

    def getTourneyLim(self) -> tuple[Any, ...]:  # noqa: N802  # pylint: disable=invalid-name
        return ()

    def getTourneyBuyin(self) -> tuple[Any, ...]:  # noqa: N802  # pylint: disable=invalid-name
        return ()

    def replace_placeholders_with_filter_values(self, query: str) -> str:  # noqa: N802  # pylint: disable=invalid-name
        population = "h.tourneyId IS NOT NULL" if self.kind == "tournament" else "h.tourneyId IS NULL"
        return (
            query.replace("<game_test>", "AND " + population)
            .replace("<limit_test>", "")
            .replace("<player_test>", "")
            .replace("<position_test>", "")
        )


def _qt_filters(kind: str) -> Any:
    """Make the stub a QWidget only when Qt is used, keeping fixture tests Qt-free."""
    from PySide6.QtWidgets import QWidget

    class QtStubFilters(StubFilters, QWidget):
        def __init__(self) -> None:
            StubFilters.__init__(self, kind)
            QWidget.__init__(self)

    return QtStubFilters


def viewer_module(kind: str) -> Any:
    if kind == "tournament":
        return __import__("fpdb_3_legacy.GuiTourHandViewer", fromlist=["TourHandViewer"])
    if kind == "cash":
        return __import__("fpdb_3_legacy.GuiHandViewer", fromlist=["GuiHandViewer"])
    raise ValueError(f"Unknown viewer kind: {kind}")


def create_viewer(kind: str, config: Any, database: Any, page_size: int) -> tuple[Any, Any]:
    """Construct the real viewer with only its database and sidebar substituted."""
    module = viewer_module(kind)
    filters_class = _qt_filters(kind)
    with (
        patch.object(module.Database, "Database", return_value=database),
        patch.object(module.Filters, "Filters", side_effect=lambda *_args, **_kwargs: filters_class()),
    ):
        if kind == "tournament":
            viewer = module.TourHandViewer(config, None, None)
        else:
            viewer = module.GuiHandViewer(config, None, None)
    if kind == "cash":
        viewer.page_size = page_size
    viewer.resize(1400, 820)
    viewer.show()
    return viewer, module


def no_dialogs(module: Any) -> Any:
    """Fail loudly instead of allowing a modal dialog to hang a measured run."""

    def unexpected(*args: Any, **_kwargs: Any) -> None:
        raise RuntimeError(f"Unexpected dialog during certification: {args[1:3]}")

    return patch.multiple(
        module.QMessageBox,
        warning=unexpected,
        critical=unexpected,
        information=unexpected,
    )


def no_empty_state(module: Any) -> Any:
    return patch.object(module.gui_empty_state, "show_no_data", lambda *_args, **_kwargs: None)


def close_viewer(viewer: Any, database: Any, app: Any) -> None:
    viewer.deleteLater()
    app.processEvents()
    database.close_connection()
