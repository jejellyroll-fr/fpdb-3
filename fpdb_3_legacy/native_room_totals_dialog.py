"""Display native totals for the All rooms sidebar selection."""

from decimal import Decimal

from PySide6.QtWidgets import QDialog, QLabel, QMessageBox, QTableWidget, QTableWidgetItem, QVBoxLayout

from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.loggingFpdb import get_logger
from fpdb_3_legacy.native_room_totals import native_cash_totals, native_tourney_totals

log = get_logger("native_room_totals")


def _selected_totals(filters):
    ids = [pid for _site, pid in filters.get_selected_players()]
    dates = filters.getDates()
    if filters.display.get("UseType") == "ring":
        from fpdb_3_legacy.ring_stats.controller import detail_filter_sql

        provider = getattr(filters, "native_detail_filters", None)
        details, cards = provider() if provider else ((), ())
        return native_cash_totals(
            filters.db, ids, dates, filters.getLimits(), filters.getGames(), filters.getCurrencies(), filters.getSeats(),
            detail_filter_sql(details, cards),
        )
    categories = filters.getTourneyCat() if filters.cbTourneyCat else None
    limits = filters.getTourneyLim() if filters.cbTourneyLim else None
    buyins = None
    if filters.cbTourneyBuyin:
        from fpdb_3_legacy.Filters import parse_tourney_buyin_key

        buyins = {parse_tourney_buyin_key(key) for key in filters.getTourneyBuyin()}
    names = filters.getTourneyTypes() if filters.cbTourney else None
    currencies = filters.getCurrencies() if filters.display.get("Currencies") else None
    return native_tourney_totals(
        filters.db,
        ids,
        dates,
        categories,
        limits,
        buyins,
        filters.getTourneyFormat(),
        filters.getSeats(),
        names,
        currencies,
    )


def show_native_totals(filters):
    """Show sidebar totals without changing the report or its saved settings."""
    try:
        totals = _selected_totals(filters)
    except Exception:  # Database failures must be surfaced to the user.
        log.exception("Could not read native room totals")
        QMessageBox.warning(filters, _("Native totals"), _("Could not read native totals."))
        return
    dialog = QDialog(filters)
    dialog.setWindowTitle(_("Native totals"))
    dialog.resize(720, 340)
    layout = QVBoxLayout(dialog)
    note = QLabel(_("SwC units are shown as stored and are not converted."))
    note.setWordWrap(True)
    layout.addWidget(note)
    headers = [_("Game type"), _("Stored currency"), _("Room unit"), _("Count"), _("Unknown"), _("Net"), _("BB/100")]
    table = QTableWidget(len(totals), len(headers), dialog)
    table.setHorizontalHeaderLabels(headers)
    table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    for row, (unit, total) in enumerate(sorted(totals.items(), key=lambda pair: repr(pair[0]))):
        bb = total.bb_per_100
        values = (
            _("Cash") if unit.game_type == "cash" else _("Tournament"),
            unit.currency,
            unit.room_unit,
            str(total.count),
            str(total.unknown),
            f"{Decimal(total.amount) / 100:.2f}" if total.count > total.unknown else "",
            f"{bb:.2f}" if bb is not None else "",
        )
        for column, value in enumerate(values):
            table.setItem(row, column, QTableWidgetItem(value))
    table.resizeColumnsToContents()
    layout.addWidget(table)
    dialog.exec()
