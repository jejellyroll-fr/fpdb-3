"""The headless bulk entry point must own the global lock before writing."""

from unittest.mock import Mock

import pytest

from fpdb_3_legacy import GuiBulkImport


@pytest.fixture
def cli(monkeypatch, tmp_path):
    source = tmp_path / "synthetic.txt"
    source.write_text("synthetic input", encoding="utf-8")
    config = Mock()
    config.get_db_parameters.return_value = {}
    config.get_import_parameters.return_value = {}
    config.get_default_paths.return_value = {}
    lock = Mock()
    lock.acquire.return_value = True
    database = Mock()
    importer = Mock()
    importer.runImport.return_value = (1, 0, 0, 0, 0, 1)
    importer.phh_summary.return_value = None
    importer_factory = Mock(return_value=importer)
    database_factory = Mock(return_value=database)
    monkeypatch.setattr(GuiBulkImport.Configuration, "Config", Mock(return_value=config))
    monkeypatch.setattr(GuiBulkImport.Configuration, "set_logfile", Mock())
    monkeypatch.setattr(GuiBulkImport.interlocks, "InterProcessLock", Mock(return_value=lock))
    monkeypatch.setattr(GuiBulkImport.Database, "Database", database_factory)
    monkeypatch.setattr(GuiBulkImport.Importer, "Importer", importer_factory)
    return ["-x", "-f", str(source), "--recreate-tables"], lock, database, importer, database_factory, importer_factory


def test_busy_cli_never_recreates_or_imports(cli):
    args, lock, _, _, database_factory, importer_factory = cli
    lock.acquire.return_value = False
    assert GuiBulkImport.main(args) == 1
    database_factory.assert_not_called()
    importer_factory.assert_not_called()
    lock.release.assert_not_called()


@pytest.mark.parametrize("failure", ["recreate", "construct", "close"])
def test_cli_releases_after_failure(cli, failure):
    args, lock, database, importer, _, importer_factory = cli
    target = {"recreate": database.recreate_tables, "construct": importer_factory, "close": importer.close}[failure]
    target.side_effect = RuntimeError(failure)
    with pytest.raises(RuntimeError, match=failure):
        GuiBulkImport.main(args)
    lock.release.assert_called_once_with()


def test_cli_releases_after_success(cli):
    args, lock, database, importer, _, _ = cli
    assert GuiBulkImport.main(args) == 0
    lock.acquire.assert_called_once_with(wait=False, source="Bulk import CLI")
    database.recreate_tables.assert_called_once_with()
    importer.close.assert_called_once_with()
    lock.release.assert_called_once_with()
