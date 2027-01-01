"""Run the packaged-worker probe against source before building it (#1626)."""

import pytest

from tools.hh_wave3_frozen_smoke import bundle_paths, exercise, run_bundle


def test_bundle_paths_cover_macos_app_and_onedir(tmp_path):
    app = tmp_path / "fpdb.app"
    assert bundle_paths(app) == (
        app / "Contents" / "MacOS" / "fpdb",
        app / "Contents" / "Frameworks" / "hh_wave3_frozen_smoke.py",
    )
    executable, module = bundle_paths(tmp_path / "fpdb")
    assert executable.name in {"fpdb", "fpdb.exe"}
    assert module == tmp_path / "fpdb" / "_internal" / "hh_wave3_frozen_smoke.py"


def test_existing_probe_is_never_overwritten(tmp_path):
    app = tmp_path / "fpdb.app"
    executable, module = bundle_paths(app)
    executable.parent.mkdir(parents=True)
    executable.touch()
    module.parent.mkdir(parents=True)
    module.write_text("existing", encoding="utf-8")
    with pytest.raises(SystemExit):
        run_bundle(app)
    assert module.read_text(encoding="utf-8") == "existing"


def test_dangling_probe_symlink_is_never_followed(tmp_path):
    app = tmp_path / "fpdb.app"
    executable, module = bundle_paths(app)
    executable.parent.mkdir(parents=True)
    executable.touch()
    module.parent.mkdir(parents=True)
    target = tmp_path / "outside.py"
    try:
        module.symlink_to(target)
    except OSError:
        pytest.skip("symlinks are unavailable")
    with pytest.raises(SystemExit):
        run_bundle(app)
    assert module.is_symlink()
    assert not target.exists()


@pytest.mark.qt
def test_complete_worker_smoke_from_source(qapp, tmp_path):
    assert qapp is not None
    assert exercise(tmp_path) == {
        "parser_probe": "passed",
        "preview": "validated_and_saved",
        "multifile": "independent_batches_validated_and_saved",
        "publication_guards": "conflict_change_and_retry_passed",
        "concurrent_publication": "one_winner_and_private_mapping_preserved",
        "cancel": "passed",
        "private_mapping": "created_and_reused",
        "crash_recovery": "owner_killed_and_staging_removed",
        "archive_recovery": "both_boundaries_cleaned_and_retry_passed",
        "cleanup": "passed",
    }
