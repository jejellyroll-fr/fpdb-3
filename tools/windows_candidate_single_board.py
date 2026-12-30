"""Offline single-board HUD read and paint probe for the pinned Windows candidate."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path
from types import SimpleNamespace

FIXTURE_SHA256 = "12ac30261c6b206256c62a57973674f39601121337250564bceb24d3c1b53f86"
EXPECTED = ("Td", "Qd", "5s", "Ad", "5h")


def exercise(root: Path, fixture: Path) -> dict:
    from fpdb_3_legacy import Card
    from fpdb_3_legacy.Configuration import Config
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.hh_batch.inventory import config_template
    from fpdb_3_legacy.hud_read_service import HudReadService
    from fpdb_3_legacy.Importer import Importer

    if hashlib.sha256(fixture.read_bytes()).hexdigest() != FIXTURE_SHA256:
        raise AssertionError("single-board fixture checksum differs")
    root.mkdir(parents=True, exist_ok=False)
    config_path = root / "HUD_config.xml"
    shutil.copyfile(config_template(), config_path)
    local_fixture = root / "single-board.txt"
    shutil.copyfile(fixture, local_fixture)
    config = Config(file=str(config_path))
    params = config.get_db_parameters()
    params.update({"db-server": "sqlite", "db-backend": Database.SQLITE,
                   "db-databaseName": str(root / "probe.sqlite3"), "db-path": ""})
    config.get_db_parameters = lambda: params
    db = Database(config)
    try:
        db.recreate_tables()
    finally:
        db.close_connection()
    importer = Importer(None, {"testData": False, "threads": 1}, config)
    try:
        if not importer.addImportFile(str(local_fixture), "PokerStars") or importer.runImport()[0] != 1:
            raise AssertionError("single-board import failed")
    finally:
        importer.close()

    db = Database(config)
    try:
        rows = db.connection.execute(
            "SELECT h.id, g.category FROM Hands h JOIN Gametypes g ON h.gametypeId=g.id"
        ).fetchall()
        if len(rows) != 1 or rows[0][1] != "5_omaha8":
            raise AssertionError("single-board category differs")
        hand_id, category = rows[0]
        cards = HudReadService._cards(SimpleNamespace(database=db), str(hand_id), category)
        boards = HudReadService._boards(SimpleNamespace(database=db), str(hand_id), category)
        decoded = tuple(Card.valueSuitFromCard(card or 0) for card in cards["common"])
        if decoded != EXPECTED or boards:
            raise AssertionError("single-board HUD read differs")

        _paint(cards, decoded)
        return {"status": "passed", "cards": len(decoded), "paint": "offscreen"}
    finally:
        db.close_connection()


def _paint(cards, decoded) -> None:
    from PySide6.QtGui import QColor, QPixmap
    from PySide6.QtWidgets import QApplication, QFrame, QLabel, QVBoxLayout

    from fpdb_3_legacy import Card, Mucked

    app = QApplication.instance() or QApplication([])
    images = {0: QPixmap(30, 42)}
    images[0].fill(QColor("black"))
    colors = {}
    for suit_index, suit in enumerate("shdc"):
        images[suit] = {}
        for rank in range(2, 15):
            color = QColor(16 + rank * 10, 24 + suit_index * 52, 180)
            pixmap = QPixmap(30, 42)
            pixmap.fill(color)
            images[suit][rank] = pixmap
            colors[suit, rank] = color
    anchor = QLabel()
    anchor.resize(240, 100)
    anchor.show()
    window = QFrame()
    layout = QVBoxLayout(window)
    label = QLabel(window)
    layout.addWidget(label)
    window.seen_cards = label
    fake = SimpleNamespace(
        hud=SimpleNamespace(cards={"common": cards["common"]}), card_images=images,
        card_scale=1.0, card_width=30, card_height=42, displayed=False,
        _hud_anchor_window=lambda _seat: anchor,
    )
    fake._move_next_to_hud = lambda container, seat, width=None, height=None: Mucked.Flop_Mucked._move_next_to_hud(
        fake, container, seat, width, height
    )
    try:
        Mucked.Flop_Mucked.update_contents(fake, window, "common")
        app.processEvents()
        pixmap = label.pixmap()
        if not window.isVisible() or pixmap is None or pixmap.isNull():
            raise AssertionError("single-board HUD paint missing")
        image = pixmap.toImage()
        dpr = pixmap.devicePixelRatio()
        for index, card in enumerate(decoded):
            expected = colors[card[1], Card.card_map[card[0]]]
            if image.pixelColor(round((index * 30 + 15) * dpr), round(20 * dpr)) != expected:
                raise AssertionError("single-board HUD paint differs")
    finally:
        window.close()
        anchor.close()


def main() -> int:
    result = Path(os.environ["FPDB_CANDIDATE_SINGLE_BOARD_RESULT"])
    try:
        evidence = exercise(
            Path(os.environ["FPDB_CANDIDATE_SINGLE_BOARD_ROOT"]),
            Path(os.environ["FPDB_CANDIDATE_SINGLE_BOARD_FIXTURE"]),
        )
    except Exception as exc:
        evidence = {"status": "failed", "error_type": type(exc).__name__}
    result.write_text(json.dumps(evidence), encoding="utf-8")
    return 0 if evidence["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
