"""List, fetch, verify, and remove opt-in external hand-history corpora.

Corpus archives are untrusted. Only data-file suffixes are materialized, and
archive paths and links are checked before any file is written.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import sys
import tarfile
import tempfile
import tomllib
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import IO

ROOT = Path(__file__).resolve().parents[2]
MANIFEST_PATH = Path(__file__).with_name("manifest.toml")
DEFAULT_CACHE = ROOT / ".cache" / "fpdb-corpus"
MAX_MEMBERS = 200_000
MAX_MEMBER_PATH = 1_024
MAX_EXPANSION_BYTES = 20 * 1024**3
LARGE_CORPUS_BYTES = 50 * 1024**2
DATA_SUFFIXES = frozenset({".phh", ".phhs", ".txt", ".log", ".json", ".jsonl", ".csv", ".md"})
HEX_SHA256 = re.compile(r"^[0-9a-f]{64}$")
CORPUS_ID = re.compile(r"^[a-z0-9][a-z0-9-]*$")
REPOSITORY_PREFIX = "repository:"


class CorpusError(ValueError):
    """Invalid corpus metadata or unsafe/unverifiable corpus data."""


class _HttpsOnlyRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.startswith("https://"):
            raise CorpusError(f"Refusing insecure redirect to {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


ERA_ID = re.compile(r"^[a-z0-9][a-z0-9-]*$")


@dataclass(frozen=True)
class Era:
    """One historical format era of a corpus, modeled independently of the others.

    Boundaries follow observed format changes of the room's client, not arbitrary dates.
    """

    id: str
    label: str
    date_range: str = ""
    notes: str = ""


# This record deliberately mirrors the reviewable provenance fields in the manifest.
@dataclass(frozen=True)
class Corpus:  # pylint: disable=too-many-instance-attributes
    id: str
    title: str
    kind: str
    format: str
    source_urls: tuple[str, ...]
    upstream: str
    version: str
    sha256: str
    compressed_size: int
    unpacked_size: int
    approximate_hand_count: int
    cash_tournament_coverage: str
    games: tuple[str, ...]
    expected_adapter: str
    site: str
    anonymized: bool | str
    license: str
    terms: str
    citation: str
    extract: str
    caveats: str
    tags: tuple[str, ...]
    archive_format: str
    # Schema v2 additions; empty on schema v1 entries.
    expected_parser: str = ""
    languages: tuple[str, ...] = ()
    eras: tuple[Era, ...] = ()

    @property
    def downloadable(self) -> bool:
        return self.archive_format in {"zip", "tar", "tar.gz", "tar.xz"}

    @property
    def cache_key(self) -> str:
        return self.sha256 or "local"


def load_registry(path: Path = MANIFEST_PATH) -> dict[str, Corpus]:
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise CorpusError(f"Cannot read corpus manifest {path}: {exc}") from exc
    version = raw.get("schema_version")
    if version not in (1, 2) or not isinstance(raw.get("corpus"), list):
        raise CorpusError("Corpus manifest must declare schema_version = 1 or 2 and [[corpus]] entries")
    entries: dict[str, Corpus] = {}
    for item in raw["corpus"]:
        try:
            entry = Corpus(
                id=item["id"],
                title=item["title"],
                kind=item["kind"],
                format=item["format"],
                source_urls=tuple(item["source_urls"]),
                upstream=item["upstream"],
                version=item["version"],
                sha256=item["sha256"],
                compressed_size=item["compressed_size"],
                unpacked_size=item["unpacked_size"],
                approximate_hand_count=item["approximate_hand_count"],
                cash_tournament_coverage=item["cash_tournament_coverage"],
                games=tuple(item["games"]),
                expected_adapter=item["expected_adapter"],
                site=item["site"],
                anonymized=item["anonymized"],
                license=item["license"],
                terms=item["terms"],
                citation=item["citation"],
                extract=item["extract"],
                caveats=item["caveats"],
                tags=tuple(item["tags"]),
                archive_format=item["archive_format"],
                expected_parser=item.get("expected_parser", ""),
                languages=tuple(item.get("languages", ())),
                eras=tuple(
                    Era(
                        id=era["id"],
                        label=era.get("label", ""),
                        date_range=era.get("date_range", ""),
                        notes=era.get("notes", ""),
                    )
                    for era in item.get("eras", ())
                ),
            )
        except (KeyError, TypeError) as exc:
            raise CorpusError(f"Corpus entry is missing required metadata: {exc}") from exc
        _validate_entry(entry)
        if entry.id in entries:
            raise CorpusError(f"Duplicate corpus id: {entry.id}")
        entries[entry.id] = entry
    return entries


def _validate_entry(entry: Corpus) -> None:
    if not CORPUS_ID.fullmatch(entry.id):
        raise CorpusError(f"Invalid corpus id: {entry.id!r}")
    if entry.kind not in {"normalized", "raw-room-hh"}:
        raise CorpusError(f"{entry.id}: kind must be normalized or raw-room-hh")
    era_ids = [era.id for era in entry.eras]
    if any(not ERA_ID.fullmatch(era_id) for era_id in era_ids):
        raise CorpusError(f"{entry.id}: era ids must match {ERA_ID.pattern}")
    if len(set(era_ids)) != len(era_ids):
        raise CorpusError(f"{entry.id}: duplicate era id")
    if any(not era.label for era in entry.eras):
        raise CorpusError(f"{entry.id}: every era needs a label")
    if not all((entry.title, entry.kind, entry.format, entry.upstream, entry.version, entry.license, entry.terms)):
        raise CorpusError(f"{entry.id}: title, kind, format, upstream, version, license, and terms are required")
    if not entry.source_urls or any(not isinstance(url, str) or not url for url in entry.source_urls):
        raise CorpusError(f"{entry.id}: source_urls must contain at least one source")
    if entry.archive_format == "none":
        _validate_local_entry(entry)
        return
    _validate_downloadable_entry(entry)


def _validate_local_entry(entry: Corpus) -> None:
    if not entry.source_urls or not all(url.startswith(REPOSITORY_PREFIX) for url in entry.source_urls):
        raise CorpusError(f"{entry.id}: checked-in entries must name repository:<path> sources")
    if entry.sha256 or entry.compressed_size or entry.unpacked_size:
        raise CorpusError(f"{entry.id}: local entries do not have archive hashes or archive sizes")


def _validate_downloadable_entry(entry: Corpus) -> None:
    if not entry.downloadable:
        raise CorpusError(f"{entry.id}: unsupported archive format {entry.archive_format!r}")
    if not HEX_SHA256.fullmatch(entry.sha256):
        raise CorpusError(f"{entry.id}: sha256 must be 64 lowercase hexadecimal characters")
    if entry.compressed_size <= 0 or entry.unpacked_size < 0 or entry.approximate_hand_count < 0:
        raise CorpusError(f"{entry.id}: sizes and hand count must be non-negative (compressed_size must be positive)")
    required_metadata = (
        entry.games,
        entry.cash_tournament_coverage,
        entry.expected_adapter,
        entry.citation,
        entry.extract,
        entry.caveats,
    )
    if any(not value for value in required_metadata):
        raise CorpusError(
            f"{entry.id}: games, cash/tournament coverage, expected_adapter, citation, extraction, and caveats are required"
        )
    if not entry.tags:
        raise CorpusError(f"{entry.id}: at least one tag is required")
    for url in entry.source_urls:
        if not url.startswith("https://"):
            raise CorpusError(f"{entry.id}: external corpus URLs must use HTTPS")


def cache_root() -> Path:
    override = os.environ.get("FPDB_CORPUS_CACHE")
    return Path(override).expanduser() if override else DEFAULT_CACHE


def corpus_dir(corpus: Corpus, cache: Path) -> Path:
    path = cache / corpus.id / corpus.cache_key
    if not path.resolve().is_relative_to(cache.resolve()):
        raise CorpusError(f"Corpus cache path escapes the cache root: {path}")
    return path


def _archive_path(corpus: Corpus, cache: Path) -> Path:
    path = cache / corpus.id / f"{corpus.cache_key}.{corpus.archive_format.replace('.', '-')}.archive"
    if not path.resolve().is_relative_to(cache.resolve()):
        raise CorpusError(f"Corpus archive path escapes the cache root: {path}")
    return path


def _read_stream(source: IO[bytes], destination: Path, expected_size: int) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with destination.open("wb") as output:
        while chunk := source.read(1024 * 1024):
            size += len(chunk)
            if size > expected_size:
                raise CorpusError(f"Download is larger than its manifest size ({expected_size} bytes)")
            digest.update(chunk)
            output.write(chunk)
    return digest.hexdigest(), size


def download_archive(corpus: Corpus, cache: Path) -> Path:
    destination = _archive_path(corpus, cache)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        digest, size = sha256_file(destination)
        if digest == corpus.sha256 and size == corpus.compressed_size:
            return destination
        destination.unlink()
    errors = []
    for url in corpus.source_urls:
        temporary = destination.with_suffix(destination.suffix + ".part")
        temporary.unlink(missing_ok=True)
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "fpdb-3-corpus/1"})
            with _open_url(request, timeout=60) as response:
                final_url = response.geturl()
                if not final_url.startswith("https://"):
                    raise CorpusError(f"Refusing insecure redirect to {final_url}")
                digest, size = _read_stream(response, temporary, corpus.compressed_size)
            if size != corpus.compressed_size:
                raise CorpusError(f"Archive size mismatch: expected {corpus.compressed_size}, got {size}")
            if digest != corpus.sha256:
                raise CorpusError(f"SHA-256 mismatch: expected {corpus.sha256}, got {digest}")
            temporary.replace(destination)
            return destination
        except Exception as exc:  # noqa: BLE001 - try the next declared mirror after any transport/validation error.
            temporary.unlink(missing_ok=True)
            errors.append(f"{url}: {exc}")
    raise CorpusError("All corpus sources failed:\n  " + "\n  ".join(errors))


def _open_url(request: urllib.request.Request, *, timeout: int):
    opener = urllib.request.build_opener(_HttpsOnlyRedirect)
    return opener.open(request, timeout=timeout)


def sha256_file(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def _safe_member_path(raw_name: str, root: Path) -> Path:
    if not raw_name or len(raw_name) > MAX_MEMBER_PATH or "\x00" in raw_name:
        raise CorpusError(f"Unsafe archive member path: {raw_name!r}")
    if "\\" in raw_name:
        raise CorpusError(f"Archive member uses a platform-specific separator: {raw_name!r}")
    posix = PurePosixPath(raw_name)
    windows = PureWindowsPath(raw_name)
    if posix.is_absolute() or windows.is_absolute() or windows.drive or any(part in {"", ".", ".."} for part in posix.parts):
        raise CorpusError(f"Archive member escapes the extraction directory: {raw_name!r}")
    destination = root.joinpath(*posix.parts)
    if not destination.resolve().is_relative_to(root.resolve()):
        raise CorpusError(f"Archive member escapes the extraction directory: {raw_name!r}")
    return destination


def _allowed_data_file(path: Path) -> bool:
    return path.suffix.casefold() in DATA_SUFFIXES


def _expansion_limit(corpus: Corpus) -> int:
    if corpus.unpacked_size <= 0:
        return MAX_EXPANSION_BYTES
    return min(MAX_EXPANSION_BYTES, max(1024 * 1024, int(corpus.unpacked_size * 1.15) + 1024 * 1024))


def _copy_limited(source: IO[bytes], destination: Path, current_total: int, limit: int) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("xb") as output:
        while chunk := source.read(1024 * 1024):
            size += len(chunk)
            if current_total + size > limit:
                raise CorpusError(f"Archive exceeds its expansion limit of {limit} bytes")
            digest.update(chunk)
            output.write(chunk)
    return digest.hexdigest(), size


def _extract_zip(archive: Path, root: Path, corpus: Corpus) -> dict[str, dict[str, str | int]]:
    files: dict[str, dict[str, str | int]] = {}
    total = 0
    with zipfile.ZipFile(archive) as source:
        members = source.infolist()
        if len(members) > MAX_MEMBERS:
            raise CorpusError(f"Archive has too many members ({len(members)} > {MAX_MEMBERS})")
        for member in members:
            # ZipInfo.filename normalizes backslashes to slashes on Windows.
            # Validate the archive's original name so platform-specific
            # separators are rejected consistently on every OS.
            path = _safe_member_path(member.orig_filename.rstrip("/"), root)
            if member.is_dir():
                continue
            mode = (member.external_attr >> 16) & 0xFFFF
            if stat.S_ISLNK(mode):
                raise CorpusError(f"Archive symlinks are not allowed: {member.filename}")
            file_type = stat.S_IFMT(mode)
            if file_type and not stat.S_ISREG(mode):
                raise CorpusError(f"Archive special files are not allowed: {member.filename}")
            if member.flag_bits & 0x1:
                raise CorpusError(f"Encrypted zip members are not allowed: {member.filename}")
            if not _allowed_data_file(path):
                continue
            if member.file_size > _expansion_limit(corpus):
                raise CorpusError(f"Archive member exceeds the expansion limit: {member.filename}")
            with source.open(member) as stream:
                digest, size = _copy_limited(stream, path, total, _expansion_limit(corpus))
            total += size
            files[path.relative_to(root).as_posix()] = {"sha256": digest, "size": size}
    return files


def _extract_tar(archive: Path, root: Path, corpus: Corpus) -> dict[str, dict[str, str | int]]:
    files: dict[str, dict[str, str | int]] = {}
    total = 0
    with tarfile.open(archive, mode="r:*") as source:
        members = source.getmembers()
        if len(members) > MAX_MEMBERS:
            raise CorpusError(f"Archive has too many members ({len(members)} > {MAX_MEMBERS})")
        for member in members:
            path = _safe_member_path(member.name.rstrip("/"), root)
            if member.isdir():
                continue
            if not member.isfile():
                raise CorpusError(f"Archive links and special files are not allowed: {member.name}")
            if not _allowed_data_file(path):
                continue
            if member.size > _expansion_limit(corpus):
                raise CorpusError(f"Archive member exceeds the expansion limit: {member.name}")
            stream = source.extractfile(member)
            if stream is None:
                raise CorpusError(f"Could not read archive member: {member.name}")
            with stream:
                digest, size = _copy_limited(stream, path, total, _expansion_limit(corpus))
            total += size
            files[path.relative_to(root).as_posix()] = {"sha256": digest, "size": size}
    return files


def safe_extract(archive: Path, destination: Path, corpus: Corpus) -> dict[str, dict[str, str | int]]:
    if destination.exists():
        if not destination.is_dir() or any(destination.iterdir()):
            raise CorpusError(f"Extraction destination must be an empty directory: {destination}")
    else:
        destination.mkdir(parents=True)
    try:
        if corpus.archive_format == "zip":
            return _extract_zip(archive, destination, corpus)
        return _extract_tar(archive, destination, corpus)
    except (OSError, tarfile.TarError, zipfile.BadZipFile) as exc:
        raise CorpusError(f"Invalid {corpus.archive_format} archive: {exc}") from exc


def fetch(corpus: Corpus, cache: Path, *, yes: bool = False) -> Path:
    if not corpus.downloadable:
        raise CorpusError(f"{corpus.id} is a local reference entry and has no download")
    if corpus.unpacked_size > LARGE_CORPUS_BYTES and not yes:
        raise CorpusError(
            f"{corpus.id} needs about {corpus.compressed_size:,} compressed bytes and "
            f"{corpus.unpacked_size:,} extracted bytes. Re-run with --yes after checking disk space."
        )
    archive = download_archive(corpus, cache)
    target = corpus_dir(corpus, cache)
    marker = target / ".fpdb-corpus.json"
    if target.exists():
        if not marker.is_file():
            raise CorpusError(f"Refusing to overwrite an unrecognized cache directory: {target}")
        metadata = _load_cache_metadata(corpus, marker)
        if metadata.get("id") == corpus.id and metadata.get("sha256") == corpus.sha256:
            verify(corpus, cache)
            return target
        raise CorpusError(f"Cache marker does not match {corpus.id}; remove it with --remove before fetching again")
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{corpus.id}-", dir=target.parent))
    try:
        files = safe_extract(archive, staging, corpus)
        if not files:
            raise CorpusError("Archive contains no allowed poker data files")
        metadata = {"id": corpus.id, "version": corpus.version, "sha256": corpus.sha256, "files": files}
        (staging / ".fpdb-corpus.json").write_text(json.dumps(metadata, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        staging.replace(target)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    print(f"Fetched {corpus.id} into {target}")
    return target


def verify(corpus: Corpus, cache: Path) -> Path:
    if not corpus.downloadable:
        raise CorpusError(f"{corpus.id} is a local reference entry; no cache to verify")
    archive = _archive_path(corpus, cache)
    if not archive.is_file():
        raise CorpusError(f"Archive is not cached: {archive}; fetch {corpus.id} first")
    _verify_archive(corpus, archive)
    target = corpus_dir(corpus, cache)
    marker = target / ".fpdb-corpus.json"
    if not marker.is_file():
        raise CorpusError(f"Extracted corpus is not cached: {target}; fetch {corpus.id} first")
    metadata = _load_cache_metadata(corpus, marker)
    _verify_extracted_files(corpus, target, marker, metadata)
    print(f"Verified {corpus.id}: {len(metadata['files'])} files")
    return target


def _verify_archive(corpus: Corpus, archive: Path) -> None:
    digest, size = sha256_file(archive)
    if digest != corpus.sha256 or size != corpus.compressed_size:
        raise CorpusError(f"Cached archive does not match manifest for {corpus.id}")


def _load_cache_metadata(corpus: Corpus, marker: Path) -> dict:
    try:
        metadata = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CorpusError(f"Invalid cache marker for {corpus.id}: {exc}") from exc
    if not isinstance(metadata, dict) or metadata.get("id") != corpus.id or metadata.get("sha256") != corpus.sha256 or not isinstance(metadata.get("files"), dict):
        raise CorpusError(f"Cache marker does not match manifest for {corpus.id}")
    return metadata


def _verify_extracted_files(corpus: Corpus, target: Path, marker: Path, metadata: dict) -> None:
    expected_paths = set(metadata["files"])
    actual_paths = {path.relative_to(target).as_posix() for path in target.rglob("*") if path.is_file() and path != marker}
    if actual_paths != expected_paths:
        raise CorpusError(f"Extracted files differ from cache manifest for {corpus.id}")
    for name, file_info in metadata["files"].items():
        path = _safe_member_path(name, target)
        if path.is_symlink() or not path.is_file():
            raise CorpusError(f"Missing or unsafe extracted file for {corpus.id}: {name}")
        file_digest, file_size = sha256_file(path)
        if file_digest != file_info.get("sha256") or file_size != file_info.get("size"):
            raise CorpusError(f"Extracted file failed checksum for {corpus.id}: {name}")


def remove(corpus: Corpus, cache: Path) -> None:
    target = corpus_dir(corpus, cache)
    marker = target / ".fpdb-corpus.json"
    if target.exists():
        if not marker.is_file():
            raise CorpusError(f"Refusing to remove an unrecognized cache directory: {target}")
        _load_cache_metadata(corpus, marker)
        shutil.rmtree(target)
    _archive_path(corpus, cache).unlink(missing_ok=True)
    print(f"Removed cached data for {corpus.id}")


def _format_size(value: int) -> str:
    if value >= 1024**3:
        return f"{value / 1024**3:.1f} GiB"
    if value >= 1024**2:
        return f"{value / 1024**2:.1f} MiB"
    if value >= 1024:
        return f"{value / 1024:.1f} KiB"
    return f"{value} B"


def list_corpora(entries: dict[str, Corpus], *, tag: str | None = None, site: str | None = None) -> list[Corpus]:
    result = []
    for corpus in sorted(entries.values(), key=lambda item: item.id):
        if tag and tag not in corpus.tags:
            continue
        if site and corpus.site.casefold() != site.casefold() and corpus.site != "multiple":
            continue
        result.append(corpus)
    return result


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    operation = parser.add_mutually_exclusive_group()
    operation.add_argument("--list", action="store_true", help="list registry entries without downloading")
    operation.add_argument("--verify", metavar="ID", help="verify the cached archive and extracted files")
    operation.add_argument("--remove", metavar="ID", help="remove a recognized cached archive and extraction")
    parser.add_argument("id", nargs="?", help="corpus id to fetch")
    parser.add_argument("--tag", help="filter list output by tag")
    parser.add_argument("--site", help="filter list output by source room")
    parser.add_argument("--json", action="store_true", help="print list output as JSON")
    parser.add_argument("--yes", action="store_true", help="allow fetching an entry over the large-corpus threshold")
    parser.add_argument("--cache", type=Path, default=cache_root(), help="override the ignored local corpus cache")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        entries = load_registry()
        if args.list:
            corpora = list_corpora(entries, tag=args.tag, site=args.site)
            if args.json:
                print(json.dumps([corpus.__dict__ for corpus in corpora], indent=2))
            else:
                for corpus in corpora:
                    size = "local reference" if not corpus.downloadable else (
                        f"{_format_size(corpus.compressed_size)} archive / {_format_size(corpus.unpacked_size)} extracted"
                    )
                    print(f"{corpus.id:24} {corpus.kind:14} {size:42} {corpus.title}")
            return 0
        action_id = args.verify or args.remove or args.id
        if not action_id:
            parser.error("choose --list, --verify ID, --remove ID, or ID to fetch")
        try:
            corpus = entries[action_id]
        except KeyError as exc:
            raise CorpusError(f"Unknown corpus id {action_id!r}; use --list to see available entries") from exc
        if args.verify:
            verify(corpus, args.cache)
        elif args.remove:
            remove(corpus, args.cache)
        else:
            fetch(corpus, args.cache, yes=args.yes)
        return 0
    except CorpusError as exc:
        print(f"corpus: error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
