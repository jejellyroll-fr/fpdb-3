"""Display native totals for the All rooms sidebar selection."""

from decimal import Decimal

from PySide6.QtWidgets import QDialog, QLabel, QMessageBox, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout

from fpdb_3_legacy.filter_options import UNKNOWN_BUYIN_KEY
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.loggingFpdb import get_logger
from fpdb_3_legacy.native_room_totals import DatedNativeLedger, native_cash_totals, native_tourney_totals
from fpdb_3_legacy.stake_keys import parse_tourney_buyin_key

log = get_logger("native_room_totals")


def _selected_totals(filters, ledger=None):
    ids = [pid for _site, pid in filters.get_selected_players()]
    dates = filters.getDates()
    if filters.display.get("UseType") == "ring":
        provider = getattr(filters, "native_detail_filters", None)
        details, cards = provider() if provider else ((), ())
        return native_cash_totals(
            filters.db, ids, dates, filters.getLimits(), filters.getGames(), filters.getCurrencies(), filters.getSeats(),
            details, cards, ledger,
        )
    categories = filters.getTourneyCat() if filters.cbTourneyCat else None
    limits = filters.getTourneyLim() if filters.cbTourneyLim else None
    buyins = None
    if filters.cbTourneyBuyin:
        buyins = {
            (None, None, None) if key == UNKNOWN_BUYIN_KEY else parse_tourney_buyin_key(key)
            for key in filters.getTourneyBuyin()
        }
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
        ledger,
    )


def show_native_totals(filters):
    """Show sidebar totals without changing the report or its saved settings."""
    try:
        try:
            totals = _selected_totals(filters)
        finally:
            filters.end_read_transaction()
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

    def show_projection():
        from fpdb_3_legacy.historical_fx_dialog import HistoricalFxDialog

        ledger = DatedNativeLedger()
        try:
            try:
                selected = _selected_totals(filters, ledger)
            finally:
                filters.end_read_transaction()
        except Exception:
            log.exception("Could not read dated room totals")
            QMessageBox.warning(dialog, _("Native totals"), _("Could not read native totals."))
            return
        unknown = sum(total.unknown for total in selected.values())
        preview = HistoricalFxDialog(ledger.amounts, dialog, excluded=unknown + ledger.undated)
        preview.exec()

    projection = QPushButton(_("Historical currency projection"), dialog)
    projection.clicked.connect(show_projection)
    layout.addWidget(projection)
    dialog.exec()
