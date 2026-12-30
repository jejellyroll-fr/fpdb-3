"""Individual persisted UTC controls for the SwC corpus."""

from datetime import UTC, datetime

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer
from tests.helpers import analytics_golden as golden
from tests.test_swc_timezones import FIXTURE


@pytest.fixture(scope="module")
def imported_rows(tmp_path_factory):
    config = golden.build_config(tmp_path_factory.mktemp("swc-corpus"))
    db = Database(config)
    db.recreate_tables()
    paths = (
        FIXTURE,
        FIXTURE.with_name("PLO-8max-mBTC-0.04-0.08-double-board-bomb-pot-20261108.txt"),
        FIXTURE.with_name("Pineapple-8max-tour-20261108.txt"),
    )

    def read():
        cursor = db.get_cursor()
        cursor.execute("SELECT siteHandNo,startTime FROM Hands ORDER BY startTime,id")
        return [
            (hid, datetime.fromisoformat(str(stamp)).replace(tzinfo=UTC).isoformat())
            for hid, stamp in cursor.fetchall()
        ]

    try:
        for path in paths:
            importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
            importer.database = db
            importer.addImportFile(str(path), "SealsWithClubs")
            importer.runImport()
            if path == paths[-1]:
                first = read()
        for path in paths:
            importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
            importer.database = db
            importer.addImportFile(str(path), "SealsWithClubs")
            importer.runImport()
        assert read() == first
        assert len(first) == len(dict(first)) == 4
        return dict(first)
    finally:
        db.disconnect()


@pytest.mark.parametrize(
    ("hand_id", "expected"),
    [
        pytest.param(305151477, "2026-11-08T17:10:02+00:00", id="SWC-04"),
        pytest.param(305151389, "2026-11-08T17:05:41+00:00", id="SWC-05"),
        pytest.param(305151201, "2026-11-08T16:56:19+00:00", id="SWC-06"),
        pytest.param(305152125, "2026-11-08T17:30:23+00:00", id="SWC-07"),
    ],
)
def test_persisted_corpus_timestamp(imported_rows, hand_id, expected):
    assert imported_rows[hand_id] == expected
