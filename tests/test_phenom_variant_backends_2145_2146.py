"""Verify mixed Phenom Stud and Draw identities on disposable SQL databases."""

import os
import tempfile
from contextlib import ExitStack
from io import StringIO
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.GuiReplayer import TableState
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.Importer import Importer
from tests.test_atomic_hand_admission_2166 import counts
from tests.test_phenom_draw_2146 import VARIANTS, _history
from tests.test_phenom_stud_2145 import STUD


@pytest.fixture(params=["sqlite", *filter(None, os.environ.get("FPDB_PHENOM_VARIANT_ENGINES", "").split(","))])
def phenom_db(request, legacy_config):
    with ExitStack() as stack:
        if request.param != "sqlite":
            from tools.wave9_database_parity import _server

            directory = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-phenom-var-", dir="/tmp"))
            params = stack.enter_context(_server(request.param, Path(directory), None))
            legacy_config.get_db_parameters().update(params)
        db = Database(legacy_config)
        stack.callback(db.disconnect)
        db.recreate_tables()
        yield db


def import_file(config, db, path):
    importer = Importer(None, {"testData": False, "threads": 1}, config)
    importer.database.disconnect()
    importer.database = db
    try:
        assert importer.addImportFile(str(path), "Phenom")
        return importer.runImport()
    finally:
        importer.database = None
        importer.close()


def test_mixed_variants_survive_reload(phenom_db, legacy_config, tmp_path):
    cases = []
    for label, category in (
        ("7 Card Stud", "studhi"),
        ("7 Card Stud Hi/Lo", "studhilo"),
        ("Razz", "razz"),
        ("2-7 Razz", "27_razz"),
    ):
        cases.append((STUD.replace("7 Card Stud Hi/Lo", label), category))
    for label, category, cards, rounds in VARIANTS:
        cases.append((_history(label, cards, rounds), category))
    sources = []
    for index, (source, _) in enumerate(cases, 1):
        old_id = source.split("#", 1)[1].split(":", 1)[0]
        sources.append(source.replace(old_id, f"{index:012x}"))
    path = tmp_path / "mixed.txt"
    path.write_text("\n".join(sources), encoding="utf-8")
    conflict = tmp_path / "conflict.txt"
    conflict.write_text(sources[0].replace("Alpha", "Other"), encoding="utf-8")
    assert import_file(legacy_config, phenom_db, path)[:2] == (len(cases), 0)
    phenom_db.commit()
    before = counts(phenom_db)
    assert before["Hands"] == len(cases)
    fresh = Database(legacy_config)
    try:
        cursor = fresh.get_cursor()
        try:
            cursor.execute("SELECT h.id, g.category FROM Hands h JOIN Gametypes g ON g.id=h.gametypeId")
            rows = list(cursor.fetchall())
            cursor.execute(
                "SELECT hp.handId, p.name, hp.totalProfit FROM HandsPlayers hp JOIN Players p ON p.id=hp.playerId"
            )
            profits_by_hand = {}
            for hand_id, name, profit in cursor.fetchall():
                profits_by_hand.setdefault(hand_id, {})[name] = profit
        finally:
            cursor.close()
        assert sorted(category for _, category in rows) == sorted(category for _, category in cases)
        for hand_id, category in rows:
            hand = hand_factory(hand_id, legacy_config, fresh)
            assert hand.gametype["category"] == category
            profits = profits_by_hand[hand_id]
            state = TableState(hand)
            state.startPhase(hand.allStreets[0])
            if category in ("studhi", "studhilo", "razz", "27_razz"):
                assert profits == {"Alpha": 375, "Bravo": -425}
                assert hand.phenomStudShows["Bravo"][:2] == ["Ks", "Kd"]
                assert "Ks" not in state.players["Bravo"].holecards
            else:
                assert profits == {"Aster": 180, "Beryl": -200}
                assert sum(action[1] == "discards" for action in hand.actions["DRAWONE"]) == 2
            output = StringIO()
            hand.writeHand(output)
            assert "Total pot" in output.getvalue()
        assert import_file(legacy_config, fresh, path)[:2] == (0, len(cases))
        assert counts(fresh) == before
        assert import_file(legacy_config, fresh, conflict)[0] == 0
        assert counts(fresh) == before
    finally:
        fresh.disconnect()
