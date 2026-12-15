from __future__ import annotations

import hashlib
import io
import tarfile
import zipfile
from dataclasses import replace
from pathlib import Path

import pytest

from tools.corpus import fetch as corpus_fetch


def _entries():
    return corpus_fetch.load_registry()


def _zip_bytes(*, malicious: str | None = None, symlink: bool = False) -> bytes:
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        member_name = malicious or "phh-dataset/data/hand.phh"
        info = zipfile.ZipInfo(member_name)
        # ZipInfo normalizes backslashes on Windows during construction. Set
        # filename back to the requested archive name so this fixture can
        # exercise validation of a raw platform-specific separator.
        info.filename = member_name
        if symlink:
            info.create_system = 3
            info.external_attr = (0o120777 << 16) | 0xA000
            archive.writestr(info, "../../outside")
        else:
            archive.writestr(info, "variant = 'NT'\n")
        archive.writestr("phh-dataset/data/run.py", "raise RuntimeError('must not extract')\n")
    return stream.getvalue()


def _zip_corpus(data: bytes, *, unpacked_size: int = 1024) -> corpus_fetch.Corpus:
    source = _entries()["phh-dataset-v4"]
    return replace(
        source,
        id="test-corpus",
        title="test corpus",
        source_urls=("https://example.test/test-corpus.zip",),
        version="test-v1",
        sha256=hashlib.sha256(data).hexdigest(),
        compressed_size=len(data),
        unpacked_size=unpacked_size,
    )


def test_manifest_has_unique_versioned_entries_and_separates_kinds():
    entries = _entries()

    assert len(entries) == 3
    assert entries["phh-dataset-v4"].kind == "normalized"
    assert entries["phh-dataset-v4"].sha256 == "56d87518476d284704b28b169e682938ff116dd3a97f95d3a05f8a66b3fe25dc"
    assert "WSOP" in entries["phh-dataset-v4"].cash_tournament_coverage
    assert entries["fpdb-native-fixtures"].kind == "raw-room-hh"
    assert not entries["fpdb-native-fixtures"].downloadable
    assert entries["fpdb-phh-fixtures"].kind == "normalized"
    assert not entries["fpdb-phh-fixtures"].downloadable


def test_manifest_rejects_unknown_kinds_and_downloadable_entries_without_checksums():
    remote = _entries()["phh-dataset-v4"]
    with pytest.raises(corpus_fetch.CorpusError, match="kind must be"):
        corpus_fetch._validate_entry(replace(remote, kind="unclassified"))
    with pytest.raises(corpus_fetch.CorpusError, match="sha256"):
        corpus_fetch._validate_entry(replace(remote, sha256=""))


def test_checked_in_entries_must_point_into_the_repository():
    local = _entries()["fpdb-phh-fixtures"]
    with pytest.raises(corpus_fetch.CorpusError, match="repository:<path>"):
        corpus_fetch._validate_entry(replace(local, source_urls=("https://example.test/hands.zip",)))
    with pytest.raises(corpus_fetch.CorpusError, match="archive hashes"):
        corpus_fetch._validate_entry(replace(local, sha256="0" * 64))


def test_list_filters_do_not_download_or_require_a_network(tmp_path: Path):
    entries = _entries()

    assert [entry.id for entry in corpus_fetch.list_corpora(entries, tag="normalized")] == [
        "fpdb-phh-fixtures",
        "phh-dataset-v4",
    ]
    assert [entry.id for entry in corpus_fetch.list_corpora(entries, site="PokerStars")] == ["fpdb-native-fixtures"]
    assert not list(tmp_path.iterdir())


def test_safe_extract_exposes_only_reviewable_data_files(tmp_path: Path):
    data = _zip_bytes()
    archive_path = tmp_path / "source.zip"
    archive_path.write_bytes(data)
    corpus = _zip_corpus(data)
    destination = tmp_path / "extracted"

    extracted = corpus_fetch.safe_extract(archive_path, destination, corpus)

    assert set(extracted) == {"phh-dataset/data/hand.phh"}
    assert (destination / "phh-dataset/data/hand.phh").read_text(encoding="utf-8") == "variant = 'NT'\n"
    assert not (destination / "phh-dataset/data/run.py").exists()


@pytest.mark.parametrize("name", ["../escape.phh", "/absolute.phh", "C:/drive.phh", "folder\\escape.phh"])
def test_safe_extract_rejects_escaping_paths(tmp_path: Path, name: str):
    data = _zip_bytes(malicious=name)
    archive_path = tmp_path / "source.zip"
    archive_path.write_bytes(data)

    with pytest.raises(corpus_fetch.CorpusError, match="Unsafe archive member|escapes|platform-specific"):
        corpus_fetch.safe_extract(archive_path, tmp_path / "extracted", _zip_corpus(data))

    assert not (tmp_path / "escape.phh").exists()


def test_safe_extract_rejects_zip_symlinks(tmp_path: Path):
    data = _zip_bytes(symlink=True)
    archive_path = tmp_path / "source.zip"
    archive_path.write_bytes(data)

    with pytest.raises(corpus_fetch.CorpusError, match="symlinks are not allowed"):
        corpus_fetch.safe_extract(archive_path, tmp_path / "extracted", _zip_corpus(data))


def test_safe_extract_rejects_tar_links(tmp_path: Path):
    archive_path = tmp_path / "source.tar"
    with tarfile.open(archive_path, "w") as archive:
        member = tarfile.TarInfo("dataset/alias.phh")
        member.type = tarfile.SYMTYPE
        member.linkname = "../../outside"
        archive.addfile(member)
    data = archive_path.read_bytes()
    corpus = replace(
        _zip_corpus(data),
        archive_format="tar",
        sha256=hashlib.sha256(data).hexdigest(),
        compressed_size=len(data),
    )

    with pytest.raises(corpus_fetch.CorpusError, match="links and special files are not allowed"):
        corpus_fetch.safe_extract(archive_path, tmp_path / "extracted", corpus)


def test_download_redirects_cannot_downgrade_to_http():
    handler = corpus_fetch._HttpsOnlyRedirect()

    with pytest.raises(corpus_fetch.CorpusError, match="insecure redirect"):
        handler.redirect_request(None, None, 302, "Found", {}, "http://example.test/data.zip")


class _Response(io.BytesIO):
    def geturl(self) -> str:
        return "https://example.test/test-corpus.zip"

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()


def test_fetch_verify_detects_tampering_and_remove_only_deletes_marked_cache(tmp_path: Path, monkeypatch):
    data = _zip_bytes()
    corpus = _zip_corpus(data)
    monkeypatch.setattr(corpus_fetch, "_open_url", lambda *_args, **_kwargs: _Response(data))
    cache = tmp_path / "cache"

    target = corpus_fetch.fetch(corpus, cache)
    assert (target / "phh-dataset/data/hand.phh").exists()
    assert corpus_fetch.verify(corpus, cache) == target

    (target / "phh-dataset/data/hand.phh").write_text("changed", encoding="utf-8")
    with pytest.raises(corpus_fetch.CorpusError, match="checksum"):
        corpus_fetch.verify(corpus, cache)

    corpus_fetch.remove(corpus, cache)
    assert not target.exists()
    assert not corpus_fetch._archive_path(corpus, cache).exists()


def test_large_corpus_needs_explicit_opt_in_before_network_access(tmp_path: Path, monkeypatch):
    corpus = replace(_entries()["phh-dataset-v4"], unpacked_size=corpus_fetch.LARGE_CORPUS_BYTES + 1)
    monkeypatch.setattr(corpus_fetch, "_open_url", lambda *_args, **_kwargs: pytest.fail("downloaded"))

    with pytest.raises(corpus_fetch.CorpusError, match="--yes"):
        corpus_fetch.fetch(corpus, tmp_path / "cache")


def test_fetch_refuses_local_fixture_entry(tmp_path: Path):
    local = _entries()["fpdb-native-fixtures"]

    with pytest.raises(corpus_fetch.CorpusError, match="local reference"):
        corpus_fetch.fetch(local, tmp_path / "cache")


def test_cache_size_mismatch_is_rejected_before_extraction(tmp_path: Path, monkeypatch):
    data = _zip_bytes()
    corpus = replace(_zip_corpus(data), compressed_size=len(data) + 1)
    monkeypatch.setattr(corpus_fetch, "_open_url", lambda *_args, **_kwargs: _Response(data))

    with pytest.raises(corpus_fetch.CorpusError, match="Archive size mismatch"):
        corpus_fetch.fetch(corpus, tmp_path / "cache")
