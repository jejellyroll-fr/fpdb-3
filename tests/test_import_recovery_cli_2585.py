import json
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.import_recovery_journal import RecoveryJournal, capture_record
from tests.test_import_recovery_snapshot_2585 import _copy
from tests.test_stars_room_boundaries_2163 import history
from tools.preview_import_recovery import main


@pytest.mark.usefixtures("fresh_db")
def test_list_preview_details_and_clear_are_explicit(tmp_path, legacy_config, capsys):
    profile = tmp_path / "profile"
    profile.mkdir()
    source = tmp_path / "private.txt"
    data = history("PokerStars", 1002).encode()
    source.write_bytes(data)
    journal = RecoveryJournal(profile, enabled=True)
    record_id = journal.add(capture_record(source, "stars-com", 0, len(data), "utf-8",
                                           "PokerStars", "stars-r0", "parse_error", "rejected"))
    snapshot = tmp_path / "snapshot.sqlite"
    _copy(legacy_config, snapshot)
    base = ["--profile", str(profile)]
    assert main([*base, "--list"]) == 0
    listed = capsys.readouterr().out
    assert str(source) not in listed and "Aster" not in listed
    assert json.loads(listed)[0]["id"] == record_id
    preview = [*base, "--preview", str(record_id), "--snapshot", str(snapshot), "--verified-room", "PokerStars.COM"]
    assert main(preview) == 0
    output = capsys.readouterr().out
    assert json.loads(output)["status"] == "recoverable" and "Aster" not in output
    assert main([*preview, "--show-details"]) == 0
    assert json.loads(capsys.readouterr().out)["new"]["external_id"] == "1002"
    assert main([*base, "--clear"]) == 0
    assert not journal.records() and source.read_bytes() == data


def test_preview_requires_explicit_snapshot_and_room(tmp_path, capsys):
    profile = tmp_path / "profile"
    profile.mkdir()
    assert main(["--profile", str(profile), "--preview", "1"]) == 1
    assert str(profile) not in capsys.readouterr().err
    assert not list(profile.iterdir())


def test_import_cli_requires_paired_explicit_recovery_options(tmp_path):
    from fpdb_3_legacy.GuiBulkImport import _configure_recovery, _queue_cli_import, _validate_cli_args

    source = tmp_path / "source.txt"
    source.write_text("synthetic")
    args = SimpleNamespace(xtables=True, filename=str(source), site="auto", declare_native_room="PokerStars.COM",
                           recovery_profile=tmp_path, source_namespace="stars-com",
                           overwrite_regression_sidecars=False, write_regression_sidecars=False,
                           accept_current_output_as_expected=False)
    calls = []

    class Importer:
        def enable_recovery_journal(self, path):
            calls.append(path)

        def addImportFile(self, path, *, site, source_declaration):  # pylint: disable=invalid-name
            assert path == str(source) and site == "auto"
            calls.append(source_declaration)
            return True

    assert _validate_cli_args(args, None) is None
    importer = Importer()
    _configure_recovery(importer, args)
    assert _queue_cli_import(importer, args)
    assert calls[0] == tmp_path and calls[1].id_namespace == "stars-com"
    args.source_namespace = None
    assert _validate_cli_args(args, None) == 2
    args.source_namespace = "../private"
    assert _validate_cli_args(args, None) == 2
