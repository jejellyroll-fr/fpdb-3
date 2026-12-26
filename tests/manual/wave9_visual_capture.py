"""Private Wave 9 Research visual QA using an anonymized repository fixture."""

import argparse
import builtins
import gettext
import io
import json
import re
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock


def capture(ctx, widget, name, extra=None):
    ctx.app.processEvents()
    assert widget.grab().save(str(ctx.args.out / f"{name}.png"))
    ctx.manifest["captures"][name] = {"size": [widget.width(), widget.height()], **(extra or {})}


def open_source(ctx, table, item, source_column, browser, db, label):
    source = table.item(item.row(), source_column).data(ctx.Qt.ItemDataRole.UserRole + 3)
    expected_id = source["database_hand_id"]
    cursor = db.get_cursor()
    cursor.execute("SELECT siteHandNo FROM Hands WHERE id=?", (expected_id,))
    expected_site_id = cursor.fetchone()[0]
    expected_players = {row["screen_name"] for row in db.get_seat_players(expected_id).values()}
    previous_count = len(getattr(browser, "replayers", ()))
    table.scrollToItem(item)
    table.window().activateWindow()
    table.window().raise_()
    ctx.app.processEvents()
    ctx.QTest.qWait(100)
    point = table.visualItemRect(item).center()
    ctx.QTest.mouseClick(table.viewport(), ctx.Qt.MouseButton.LeftButton, pos=point)
    ctx.QTest.mouseDClick(table.viewport(), ctx.Qt.MouseButton.LeftButton, pos=point)
    ctx.QTest.qWait(100)
    ctx.app.processEvents()
    assert len(browser.replayers) == previous_count + 1
    replayer = browser.replayers[-1]
    assert replayer.shared_hand_id == expected_id
    assert str(replayer.shared_hand.handid) == str(expected_site_id)
    assert {row[1] for row in replayer.shared_hand.players} == expected_players
    capture(ctx, replayer, f"replayer-{label}", {"database_hand_id": expected_id, "site_hand_id": expected_site_id})
    ctx.manifest["interactions"][label] = {
        "database_hand_id": expected_id,
        "site_hand_id": expected_site_id,
        "players_match": True,
    }
    replayer.close()
    ctx.app.processEvents()


def exercise_views(ctx, db, report, config):
    browser = ctx.GuiResearchBrowser(None, None, None, db=db)
    browser.conf = config
    browser.sql = db.sql
    browser.main_window = MagicMock()
    browser.resize(1280, 720)
    browser.show()
    browser.set_metric("draw_advantage")
    browser.run_query()
    deadline = time.monotonic() + 30
    while browser._worker is not None and time.monotonic() < deadline:
        ctx.app.processEvents()
        time.sleep(0.01)
    assert browser._worker is None
    assert isinstance(browser._last_result, ctx.DrawAdvantageResearchReport), type(browser._last_result)
    worker_report = browser._last_result
    for field in ("rates", "draw_matrix", "decision_ledger", "coverage"):
        if getattr(worker_report, field) != getattr(report, field):
            raise AssertionError(f"Worker result differs in {field}")
    report = worker_report
    browser.pane_switcher.set_active(1)
    ctx.app.processEvents()
    capture(
        ctx,
        browser,
        "rates-1280",
        {"rows": browser.result_table.rowCount(), "candidate_hands": report.coverage["candidate_hands"]},
    )
    rate = next(r for r in report.rates if r.denominator > 0)
    rows = [
        r
        for r in report.decision_ledger
        if (r["variant"], r["rule_version"], r["draw_number"], r["metric"])
        == (rate.variant, rate.rule_version, rate.draw_number, rate.metric)
    ]
    ledger = ctx._DrawDecisionLedgerDialog(browser, rate, rows)
    ledger.resize(1040, 420)
    ledger.show()
    capture(ctx, ledger, "ledger-1040", {"rows": ledger.table.rowCount(), "metric": rate.metric})
    ledger.table.setSortingEnabled(True)
    ledger.table.sortItems(0, ctx.Qt.SortOrder.DescendingOrder)
    open_source(ctx, ledger.table, ledger.table.item(0, 0), 0, browser, db, "ledger")
    ledger.close()
    browser.draw_result_tabs.setCurrentIndex(1)
    browser.draw_matrix_detail_tabs.setCurrentIndex(0)
    ctx.app.processEvents()
    table = browser.draw_matrix_table
    assert table.rowCount() > 0
    capture(ctx, browser, "matrix-1280", {"pairwise_rows": table.rowCount()})
    table.setSortingEnabled(True)
    table.sortItems(6, ctx.Qt.SortOrder.DescendingOrder)
    ctx.app.processEvents()
    ledger_id = ctx.manifest["interactions"]["ledger"]["database_hand_id"]
    row_index = next(
        row
        for row in range(table.rowCount())
        if table.item(row, 6).data(ctx.Qt.ItemDataRole.UserRole + 3)["database_hand_id"] != ledger_id
    )
    item = table.item(row_index, 6)
    assert item is not None
    open_source(ctx, table, item, 6, browser, db, "matrix")
    browser.draw_matrix_detail_tabs.setCurrentIndex(1)
    capture(ctx, browser, "multiway-1280", {"summary_rows": browser.draw_matrix_summary.rowCount()})
    browser.resize(900, 600)
    browser.draw_matrix_detail_tabs.setCurrentIndex(0)
    capture(ctx, browser, "matrix-900", {"pairwise_rows": table.rowCount()})
    return browser


def exercise_filters(ctx, browser, report):
    browser.pane_switcher.set_active(0)
    browser._append_filter_row(ctx.rb.filter_spec("player"))
    filter_row = browser._filter_rows[-1]
    filter_row.value_edit.setFocus()
    ctx.QTest.keyClicks(filter_row.value_edit, "P18")
    assert filter_row.value() == "P18"
    browser.run_query()
    deadline = time.monotonic() + 30
    while browser._worker is not None and time.monotonic() < deadline:
        ctx.app.processEvents()
        time.sleep(0.01)
    assert browser._worker is None
    filtered = browser._last_result
    assert isinstance(filtered, ctx.DrawAdvantageResearchReport)
    assert 0 < filtered.coverage["candidate_hands"] < report.coverage["candidate_hands"]
    browser.pane_switcher.set_active(1)
    capture(ctx, browser, "filtered-900", {"candidate_hands": filtered.coverage["candidate_hands"]})
    states = (
        ("zero", {"numerator": 0, "denominator": 5}),
        ("unknown", {"unknown": 1}),
        ("unsupported", {"unsupported": 1}),
        ("below", {"numerator": 1, "denominator": 2}),
        ("no_data", {}),
    )
    rates = tuple(ctx.DrawResearchRate.from_counts("27_3draw", name, 1, "fold_vs_pat", counts, 5)
                  for name, counts in states)
    expected = (("ok", 0.0), ("unknown", None), ("unsupported", None),
                ("below_sample", None), ("no_data", None))
    actual = tuple((rate.state, rate.rate) for rate in rates)
    if actual != expected:
        raise AssertionError(f"Unexpected boundary rates {actual!r}")
    boundary = ctx.DrawAdvantageResearchReport(filters={}, min_sample=5, rates=rates, coverage={"candidate_hands": 1})
    browser._render_draw_advantage(boundary)
    capture(ctx, browser, "boundary-900", {"states": [r.state for r in rates], "rates": [r.rate for r in rates]})
    browser._render_draw_advantage(
        ctx.DrawAdvantageResearchReport(filters={}, min_sample=1, rates=(), coverage={"candidate_hands": 0})
    )
    capture(ctx, browser, "empty-900")
    assert not browser.draw_result_tabs.isTabVisible(1)


def install_translation(language):
    if language == "fr":
        from fpdb_3_legacy.i18n_compile import generate_mo, parse_po

        trans = gettext.GNUTranslations(io.BytesIO(generate_mo(parse_po(Path("locale/fpdb-fr_FR.po")))))
    else:
        trans = gettext.NullTranslations()
    trans.install()
    if not callable(getattr(builtins, "_", None)):
        raise RuntimeError("Translation function was not installed")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--language", choices=("en", "fr"), required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    install_translation(args.language)

    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from fpdb_3_legacy import research_browser as rb
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.GuiResearchBrowser import GuiResearchBrowser, _DrawDecisionLedgerDialog
    from fpdb_3_legacy.Importer import Importer
    from fpdb_3_legacy.research_draw_advantage import (
        DrawAdvantageResearchReport,
        DrawResearchRate,
        run_draw_advantage_research,
    )
    from tests.helpers.analytics_golden import build_config

    app = QApplication([])
    manifest = {"language": args.language, "platform": "Qt offscreen", "captures": {}, "interactions": {}}
    ctx = SimpleNamespace(
        app=app,
        args=args,
        manifest=manifest,
        Qt=Qt,
        QTest=QTest,
        GuiResearchBrowser=GuiResearchBrowser,
        _DrawDecisionLedgerDialog=_DrawDecisionLedgerDialog,
        rb=rb,
        DrawAdvantageResearchReport=DrawAdvantageResearchReport,
        DrawResearchRate=DrawResearchRate,
    )

    with tempfile.TemporaryDirectory(prefix="fpdb-wave9-visual-db-") as temp:
        tmp = Path(temp)
        config = build_config(tmp)
        db = Database(config)
        db.recreate_tables()
        source = Path("regression-test-files/cash/Stars/Draw/3-Draw-Limit-USD-0.10-0.20-200911.txt")
        text = source.read_text(encoding="utf-8")
        players = sorted(set(re.findall(r"(?m)^Seat \d+: (.*?) \(", text)), key=lambda name: (-len(name), name))
        aliases = {name: f"P{i}" for i, name in enumerate(players, 1)}
        for name, alias in aliases.items():
            text = re.sub(rf"(?<![\w]){re.escape(name)}(?![\w])", alias, text)
        text = re.sub(r"(?m)^Table '[^']+'", "Table 'Synthetic W9'", text)
        ids = iter(range(990000000001, 990000000100))
        text = re.sub(r"(PokerStars Game #)\d+", lambda m: f"{m.group(1)}{next(ids)}", text)
        fixture = tmp / "synthetic-triple-draw.txt"
        fixture.write_text(text, encoding="utf-8")
        importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
        importer.database = db
        importer.addImportFile(str(fixture), "PokerStars")
        assert importer.runImport()[0] > 0
        report = run_draw_advantage_research(db, {})
        assert report.draw_matrix and report.rates and report.decision_ledger

        browser = exercise_views(ctx, db, report, config)
        exercise_filters(ctx, browser, report)
        browser.close()
        db.disconnect()

    (args.out / "manifest.json").write_text(json.dumps(manifest, indent=2, default=str), encoding="utf-8")


if __name__ == "__main__":
    main()
