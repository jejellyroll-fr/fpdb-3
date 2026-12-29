"""Local archive plans never extract or run downloaded code (#1473)."""

import io
import stat
import tarfile
import zipfile

import pytest

from fpdb_3_legacy.tiramisu.archive_plan import ArchivePlanError, plan_archive


@pytest.mark.parametrize("kind", ["zip", "tar.gz"])
def test_plan_finds_nested_and_ambiguous_roots_without_extracting(tmp_path, kind):
    entries = {
        "wrapper/source/pyproject.toml": b"source",
        "wrapper/source/fpdb_3_legacy/fpdb.pyw": b"never execute",
        "release/fpdb.exe": b"binary",
        "release/_internal/gfx/table.png": b"image",
    }
    archive = tmp_path / f"download.{kind}"
    if kind == "zip":
        with zipfile.ZipFile(archive, "w") as out:
            for name, data in entries.items():
                out.writestr(name, data)
    else:
        with tarfile.open(archive, "w:gz") as out:
            for name, data in entries.items():
                item = tarfile.TarInfo(name)
                item.size = len(data)
                out.addfile(item, io.BytesIO(data))
    plan = plan_archive(archive)
    assert plan.roots == ("release", "wrapper/source")
    assert plan.entry_count == 4
    assert plan.expanded_bytes == sum(map(len, entries.values()))
    assert list(tmp_path.iterdir()) == [archive]


@pytest.mark.parametrize("names", [
    ["../escape"], ["/absolute"], ["C:/drive"], ["dir\\escape"],
    ["dir/CON.txt"], ["dir/file."], ["dir/file", "DIR/file"],
    ["e\u0301", "é"], ["file", "file/child"],
])
def test_rejects_nonportable_or_conflicting_paths(tmp_path, names):
    archive = tmp_path / "unsafe.zip"
    with zipfile.ZipFile(archive, "w") as out:
        for name in names:
            out.writestr(name, b"x")
    with pytest.raises(ArchivePlanError):
        plan_archive(archive)


@pytest.mark.parametrize("kind", ["zip", "tar.gz"])
def test_rejects_links_and_limits(tmp_path, kind):
    archive = tmp_path / f"download.{kind}"
    if kind == "zip":
        with zipfile.ZipFile(archive, "w") as out:
            link = zipfile.ZipInfo("link")
            link.create_system = 3
            link.external_attr = (stat.S_IFLNK | 0o777) << 16
            out.writestr(link, "target")
    else:
        with tarfile.open(archive, "w:gz") as out:
            link = tarfile.TarInfo("link")
            link.type = tarfile.SYMTYPE
            link.linkname = "target"
            out.addfile(link)
    with pytest.raises(ArchivePlanError, match="Links"):
        plan_archive(archive)
    with zipfile.ZipFile(tmp_path / "large.zip", "w") as out:
        out.writestr("a", b"123")
        out.writestr("b", b"4")
    with pytest.raises(ArchivePlanError, match="size"):
        plan_archive(tmp_path / "large.zip", max_bytes=3)
    with pytest.raises(ArchivePlanError, match="entry"):
        plan_archive(tmp_path / "large.zip", max_entries=1)


def test_malformed_and_empty_archives(tmp_path):
    archive = tmp_path / "broken.zip"
    archive.write_bytes(b"not a zip")
    with pytest.raises(ArchivePlanError, match="malformed"):
        plan_archive(archive)
    with zipfile.ZipFile(archive, "w"):
        pass
    assert plan_archive(archive).roots == ()
