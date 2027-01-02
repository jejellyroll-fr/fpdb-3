"""Concurrent reviewed installations must publish exactly one complete copy."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from zipfile import ZipFile

import pytest

from fpdb_3_legacy.tiramisu.archive_install import ArchiveInstallError, install_archive
from fpdb_3_legacy.tiramisu.archive_plan import plan_archive


@pytest.mark.parametrize("round_number", range(4))
def test_concurrent_installations_preserve_winner_and_sources(tmp_path, round_number):
    archives = []
    for owner in range(2):
        path = tmp_path / f"{round_number}-{owner}.zip"
        with ZipFile(path, "w") as archive:
            archive.writestr("source/pyproject.toml", f"[project]\nname='owner-{owner}'\n")
            archive.writestr("source/fpdb_3_legacy/fpdb.pyw", f"owner-{owner}")
            archive.writestr(f"source/docs/owner-{owner}.txt", str(owner))
        archives.append((path, plan_archive(path), path.read_bytes()))

    destination = tmp_path / "installed"
    start = Barrier(2)

    def install(owner):
        path, plan, _ = archives[owner]
        start.wait(timeout=10)
        try:
            install_archive(path, destination, expected=plan)
        except ArchiveInstallError:
            return False
        return True

    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(workers.map(install, range(2)))
    assert sorted(results) == [False, True]
    winner = results.index(True)
    assert (destination / "fpdb_3_legacy/fpdb.pyw").read_text() == f"owner-{winner}"
    assert (destination / "pyproject.toml").read_text() == f"[project]\nname='owner-{winner}'\n"
    assert [entry.name for entry in (destination / "docs").iterdir()] == [f"owner-{winner}.txt"]
    assert all(path.read_bytes() == original for path, _, original in archives)
    assert not list(tmp_path.glob(".fpdb-stage-*"))
