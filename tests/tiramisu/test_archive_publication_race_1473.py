"""Exercise the platform's real atomic no-replace directory publication."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from fpdb_3_legacy.tiramisu.archive_install import ArchiveInstallCancelled, _publish


@pytest.mark.parametrize("round_number", range(8))
def test_two_publishers_cannot_replace_or_merge_each_other(tmp_path, round_number):
    sources = [tmp_path / f"source-{round_number}-{i}" for i in range(2)]
    destination = tmp_path / f"destination-{round_number}"
    for i, source in enumerate(sources):
        source.mkdir()
        (source / f"owner-{i}").write_text(str(i), encoding="utf-8")
    start = Barrier(2)

    def publish(i):
        start.wait(timeout=5)
        try:
            _publish(sources[i], destination, lambda: False)
        except OSError:
            return False
        return True

    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(workers.map(publish, range(2)))
    assert sorted(results) == [False, True]
    winner = results.index(True)
    assert [entry.name for entry in destination.iterdir()] == [f"owner-{winner}"]
    assert (destination / f"owner-{winner}").read_text(encoding="utf-8") == str(winner)
    assert not sources[winner].exists()
    assert (sources[1 - winner] / f"owner-{1 - winner}").exists()


def test_cancel_before_publication_preserves_both_paths(tmp_path):
    source, destination = tmp_path / "source", tmp_path / "destination"
    source.mkdir()
    destination.mkdir()
    (destination / "keep").write_text("unchanged", encoding="utf-8")
    with pytest.raises(ArchiveInstallCancelled):
        _publish(source, destination, lambda: True)
    assert source.is_dir()
    assert (destination / "keep").read_text(encoding="utf-8") == "unchanged"
