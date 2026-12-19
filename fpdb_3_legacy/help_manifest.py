"""Deterministic manifest of the guides a build carries offline (#1128).

``help_topics`` says *which* guide belongs to a screen and ``help_reader`` shows
one; this module says *what a build must carry* for those guides to open with no
checkout and no network, and lets a running build find them again. It is the
packaging half of the offline Help Center (#1126): #1127 rendered a guide, #1129
checks its links, and this records what a release bundles so the reader never
needs the repository to answer Help.

Three ideas, kept apart on purpose:

* **Build** -- :func:`build_manifest` walks the dependency graph from the user
  topics. Every local Markdown reference is followed and every image a reached
  page names is collected, and each file is hashed. Developer references
  (``query-engine.md`` and friends) are reached *through* the guides, so they are
  bundled as dependencies but flagged ``landing=False``: they never appear on the
  landing page, which lists only the topics a screen's Help button opens.
* **Stage** -- :func:`stage_bundle` writes the manifest and copies exactly the
  files it lists into one directory, so a packaging step bundles a
  self-contained tree that matches the manifest byte for byte. The output lives
  outside ``docs/``, which stays the single authoring source.
* **Resolve** -- :class:`BundleResolver` finds that tree from a source checkout
  or from a packaged build (PyInstaller's ``sys._MEIPASS``, PyOxidizer's
  ``Resources``), independent of the working directory, and answers a topic with
  its document, its dependencies, any missing-resource diagnostic, and an
  explicit online fallback pinned to the release tag or commit the manifest
  recorded.

The manifest is deterministic: entries are sorted by relative path, keys are
sorted, and no wall-clock timestamp is recorded, so two runs over the same
source produce byte-identical output. Like ``help_topics``, this module never
imports Qt itself, so a packaging check or a tool reads it on a headless box.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
import subprocess  # nosec B404 - fixed argv, no shell
import sys
from collections import deque
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final
from urllib.parse import unquote, urlsplit

from . import help_topics

log = logging.getLogger("help_manifest")

#: The manifest format version, so a future change can be told apart from this one.
FORMAT_VERSION: Final[int] = 1

#: The directory inside a bundle root that holds the staged guides and manifest.
BUNDLE_DIRNAME: Final[str] = "help"

#: The manifest file's name inside :data:`BUNDLE_DIRNAME`.
MANIFEST_FILENAME: Final[str] = "manifest.json"

#: The subdirectory of :data:`BUNDLE_DIRNAME` the guide files are copied into.
DOCS_SUBDIR: Final[str] = "docs"

#: Suffixes a bundled asset may carry and still be served as an image. A
#: whitelist rather than a rejection list, matching the reader's own boundary:
#: a guide can only ever cause an image read, never a stylesheet or a data file.
IMAGE_SUFFIXES: Final[frozenset[str]] = frozenset({".bmp", ".gif", ".jpeg", ".jpg", ".png", ".svg", ".webp"})

#: Entry kinds recorded in the manifest.
KIND_DOCUMENT: Final[str] = "document"
KIND_IMAGE: Final[str] = "image"
KIND_ASSET: Final[str] = "asset"

#: How long to wait for git when recording a source revision. A checkout on a
#: slow or unreachable mount must not hang a packaging step indefinitely.
GIT_TIMEOUT_SECONDS: Final[int] = 30

#: A Markdown inline link or image: ``[text](target)`` / ``![alt](target)``.
#: The same rule :mod:`tools.check_docs_links` (#1129) validates with, repeated
#: here so the manifest follows exactly the references the validator checks.
_INLINE = re.compile(r"!?\[(?P<text>[^\]]*)\]\((?P<target><[^>]*>|[^)\s]+)(?:\s+\"[^\"]*\")?\)")

#: A reference-style definition: ``[id]: target``.
_DEFINITION = re.compile(r"^ {0,3}\[(?P<id>[^\]]+)\]:\s*(?P<target><[^>]*>|\S+)", re.MULTILINE)

#: A fenced code block, whose contents are never a reference.
_FENCE = re.compile(r"^(?P<fence>```+|~~~+).*?^(?P=fence)\s*$", re.MULTILINE | re.DOTALL)

#: An inline code span. A link written inside one is an example, not a reference.
_INLINE_CODE = re.compile(r"`[^`\n]+`")


# ---------------------------------------------------------------------------
# Manifest data model
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ManifestEntry:
    """One file the bundle carries: a guide, a linked reference or an image.

    ``path`` is relative to the bundle's docs directory and always uses ``/``,
    so a manifest written on one platform resolves on another. ``topics`` lists
    the landing-topic ids whose dependency closure reaches this file; a file
    shared by several guides names them all, which is what lets the resolver
    answer "what does *this* topic need" without re-walking the graph.
    """

    path: str
    sha256: str
    kind: str
    landing: bool
    topics: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "sha256": self.sha256,
            "kind": self.kind,
            "landing": self.landing,
            "topics": list(self.topics),
        }

    @staticmethod
    def from_dict(data: dict[str, Any]) -> ManifestEntry:
        return ManifestEntry(
            path=str(data["path"]),
            sha256=str(data["sha256"]),
            kind=str(data["kind"]),
            landing=bool(data["landing"]),
            topics=tuple(str(topic) for topic in data.get("topics", ())),
        )


@dataclass(frozen=True)
class HelpManifest:
    """The deterministic description of a build's offline documentation.

    ``version`` is the application version and ``revision`` the source revision
    (a ``git describe`` string) the manifest was built from; together they pin
    the online fallback to the release the bundle was cut from. ``topics`` are
    the landing-page topic ids, in :data:`help_topics.TOPICS` order.
    """

    version: str
    revision: str
    entries: tuple[ManifestEntry, ...]
    topics: tuple[str, ...]
    format: int = FORMAT_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "format": self.format,
            "version": self.version,
            "revision": self.revision,
            "topics": list(self.topics),
            "entries": [entry.to_dict() for entry in self.entries],
        }

    @staticmethod
    def from_dict(data: dict[str, Any]) -> HelpManifest:
        return HelpManifest(
            format=int(data.get("format", FORMAT_VERSION)),
            version=str(data.get("version", "")),
            revision=str(data.get("revision", "")),
            topics=tuple(str(topic) for topic in data.get("topics", ())),
            entries=tuple(ManifestEntry.from_dict(entry) for entry in data.get("entries", ())),
        )

    def entry_for(self, path: str) -> ManifestEntry | None:
        """The entry naming *path* (a docs-relative POSIX path), or ``None``."""
        for entry in self.entries:
            if entry.path == path:
                return entry
        return None

    def entries_for_topic(self, topic_id: str) -> tuple[ManifestEntry, ...]:
        """Every entry the topic's dependency closure needs, in manifest order."""
        return tuple(entry for entry in self.entries if topic_id in entry.topics)

    def landing_entries(self) -> tuple[ManifestEntry, ...]:
        """The entries that appear on the landing page: the user guides only."""
        return tuple(entry for entry in self.entries if entry.landing)


# ---------------------------------------------------------------------------
# Building the manifest from a docs tree
# ---------------------------------------------------------------------------


def _strip_code(text: str) -> str:
    """The text with fenced blocks and inline code blanked, keeping line count."""
    without_fences = _FENCE.sub(lambda match: "\n" * match.group(0).count("\n"), text)
    return _INLINE_CODE.sub("", without_fences)


def _references_in(text: str) -> Iterator[str]:
    """Every link and image target written in *text*, in reading order.

    Remote references and same-page anchors are returned too; the caller decides
    what to do with them. Code (fenced or inline) is blanked first, so a guide
    free to show the syntax of a link never has the example resolved.
    """
    stripped = _strip_code(text)
    for match in _INLINE.finditer(stripped):
        target = match.group("target").strip("<>")
        if target:
            yield target
    for match in _DEFINITION.finditer(stripped):
        target = match.group("target").strip("<>")
        # A definition whose target is a bare word is a footnote-style marker,
        # not a reference; only a path, a URL or an anchor is one.
        if target and ("/" in target or "." in target or target.startswith("#")):
            yield target


def _resolve_reference(source: Path, docs_dir: Path, target: str) -> Path | None:
    """The file *target* names, written in *source*, or ``None`` when not bundled.

    Same-page anchors, references with a scheme, absolute paths and anything
    resolving outside *docs_dir* are not bundleable and answer ``None``.
    Percent-encoded paths are decoded first, as a browser would.
    """
    if target.startswith("#"):
        return None
    parts = urlsplit(target)
    if parts.scheme:
        # Any scheme names something other than a bundleable local file: a remote
        # one (http, https, mailto) is opened by the desktop and never fetched,
        # and an unsupported one (file:, ftp:, javascript:) is a broken reference
        # that #1129's validator reports. Neither is bundled.
        return None
    if target.startswith("/"):
        return None
    decoded = unquote(parts.path)
    if not decoded:
        return None
    candidate = (source.parent / decoded).resolve()
    try:
        candidate.relative_to(docs_dir)
    except ValueError:
        return None
    return candidate


def _sha256(path: Path) -> str:
    """The hex digest of *path*'s bytes, reading in chunks for large images."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _kind_of(path: Path) -> str:
    """The manifest kind of a bundled file, from its suffix."""
    suffix = path.suffix.lower()
    if suffix in (".md", ".markdown"):
        return KIND_DOCUMENT
    if suffix in IMAGE_SUFFIXES:
        return KIND_IMAGE
    return KIND_ASSET


def build_manifest(
    docs_dir: Path,
    topics: Iterable[help_topics.HelpTopic],
    *,
    version: str = "",
    revision: str = "",
) -> HelpManifest:
    """Walk the dependency graph from *topics* and hash every reachable file.

    The walk starts at each topic's guide and follows every local Markdown
    reference, so a developer reference linked from a guide is bundled as a
    dependency of every topic that reaches it. Files that are named but absent,
    remote, or outside *docs_dir* are simply not bundled -- a broken link is
    #1129's validator's to report, not the manifest's.
    """
    root = Path(docs_dir).resolve()
    topic_list = tuple(topics)
    # file -> set of landing-topic ids whose closure reaches it
    reached: dict[Path, set[str]] = {}
    kinds: dict[Path, str] = {}
    # Cache each document's resolved references so a shared page is parsed once.
    ref_cache: dict[Path, list[Path]] = {}
    landing_paths: set[Path] = set()
    processed: set[tuple[Path, str]] = set()
    queue: deque[tuple[Path, str]] = deque()

    for topic in topic_list:
        path = (root / topic.filename).resolve()
        landing_paths.add(path)
        queue.append((path, topic.id))

    while queue:
        path, topic_id = queue.popleft()
        if (path, topic_id) in processed:
            continue
        processed.add((path, topic_id))
        if not path.is_file():
            continue
        reached.setdefault(path, set()).add(topic_id)
        if path not in kinds:
            kinds[path] = _kind_of(path)
        if kinds[path] != KIND_DOCUMENT:
            continue
        if path not in ref_cache:
            text = path.read_text(encoding="utf-8", errors="replace")
            ref_cache[path] = [
                resolved
                for resolved in (_resolve_reference(path, root, target) for target in _references_in(text))
                if resolved is not None
            ]
        for reference in ref_cache[path]:
            queue.append((reference, topic_id))

    entries: list[ManifestEntry] = []
    for path in sorted(reached, key=lambda item: item.relative_to(root).as_posix()):
        entries.append(
            ManifestEntry(
                path=path.relative_to(root).as_posix(),
                sha256=_sha256(path),
                kind=kinds[path],
                landing=path in landing_paths,
                topics=tuple(sorted(reached[path])),
            )
        )
    return HelpManifest(
        version=version,
        revision=revision,
        entries=tuple(entries),
        topics=tuple(topic.id for topic in topic_list),
    )


# ---------------------------------------------------------------------------
# Deterministic serialization
# ---------------------------------------------------------------------------


def manifest_json(manifest: HelpManifest) -> str:
    """The manifest as deterministic JSON: sorted keys, fixed shape, one newline.

    No timestamp and no absolute path appear, so the same source always produces
    the same bytes -- which is what makes two builds comparable and a diff
    reviewable.
    """
    return json.dumps(manifest.to_dict(), sort_keys=True, indent=2, ensure_ascii=False) + "\n"


def write_manifest(manifest: HelpManifest, path: Path) -> Path:
    """Write *manifest* to *path* as deterministic JSON, creating parents."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(manifest_json(manifest), encoding="utf-8")
    return path


def read_manifest(path: Path) -> HelpManifest:
    """Read a manifest written by :func:`write_manifest`.

    Raises ``ValueError`` when the file is not a manifest this version
    understands, so a caller can reject a corrupt or future-format file rather
    than resolve against a half-read one.
    """
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"not a readable help manifest: {path}") from error
    if not isinstance(data, dict) or "entries" not in data:
        raise ValueError(f"not a help manifest: {path}")
    manifest = HelpManifest.from_dict(data)
    if manifest.format > FORMAT_VERSION:
        raise ValueError(f"manifest format {manifest.format} is newer than this build understands")
    return manifest


# ---------------------------------------------------------------------------
# Staging a self-contained bundle directory
# ---------------------------------------------------------------------------


def stage_bundle(manifest: HelpManifest, docs_dir: Path, output_dir: Path) -> Path:
    """Copy exactly the manifest's files into *output_dir* and write the manifest.

    The result is a self-contained tree::

        output_dir/
          manifest.json
          docs/            # only the files the manifest lists, same relative paths
            filters.md
            images/...

    A packaging step bundles this one directory, so what ships is exactly what
    the manifest describes -- no more (no unlisted docs) and no less (no missing
    dependency). *output_dir* is replaced wholesale on each run.
    """
    root = Path(docs_dir).resolve()
    output = Path(output_dir)
    if output.exists():
        shutil.rmtree(output)
    staged_docs = output / DOCS_SUBDIR
    for entry in manifest.entries:
        source = root / entry.path
        if not source.is_file():
            # The manifest was built from a tree that had it; a file that has
            # since vanished is skipped here and reported at resolve time.
            log.warning("Manifest lists %s but it is absent from %s; not staged", entry.path, root)
            continue
        destination = staged_docs / entry.path
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
    write_manifest(manifest, output / MANIFEST_FILENAME)
    return output


# ---------------------------------------------------------------------------
# Source revision and the pinned online fallback
# ---------------------------------------------------------------------------


def source_revision(root: Path | None = None) -> str:
    """The ``git describe`` string for *root*, or ``""`` when git cannot answer.

    A source archive with no ``.git`` and a machine without git both answer an
    empty string; the manifest then records no revision and the online fallback
    stays on the moving branch rather than pretending a pin it cannot prove.
    """
    cwd = Path(root) if root is not None else Path(__file__).resolve().parent.parent
    if getattr(sys, "frozen", False):
        return ""
    git = shutil.which("git")
    if git is None:
        return ""
    try:
        # Fixed argv (git resolved via shutil.which), no shell: a false positive
        # to document, not a real risk.
        # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit
        completed = subprocess.run(  # noqa: S603  # nosec B603
            [git, "describe", "--tags", "--always", "--dirty"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            check=True,
            cwd=str(cwd),
            timeout=GIT_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return completed.stdout.strip()


def application_version() -> str:
    """The running application's version, from the package metadata."""
    try:
        from fpdb_3_legacy import __version__
    except Exception:  # noqa: BLE001 - a version string must never break a tool
        return ""
    return str(__version__)


def pinned_ref(revision: str) -> str:
    """The git ref a published-guide URL can pin to: a commit, else a tag.

    A ``git describe`` string such as ``v3.11.1-4-g574e7de`` is not itself a ref
    GitHub can serve, so the commit it names is extracted -- the precise,
    immutable point the bundle was cut from. An exact tag (``v3.11.1``) or a bare
    commit is already a usable ref and is returned as-is. ``-dirty`` is stripped:
    a modified tree has no published counterpart.
    """
    cleaned = revision.strip()
    if cleaned.endswith("-dirty"):
        cleaned = cleaned[: -len("-dirty")]
    if not cleaned:
        return ""
    if "-g" in cleaned:
        return cleaned.rsplit("-g", 1)[1]
    return cleaned


def pinned_published_url(topic: help_topics.HelpTopic, revision: str) -> str:
    """The published guide URL pinned to *revision*, the explicit online fallback.

    :func:`help_topics.published_url` names the moving ``development`` branch; a
    reader falling back online from a packaged build wants the guide *as it was
    when the build was cut*, so the URL pins the release tag or commit the
    manifest recorded. With no revision to pin it answers the moving URL, which
    is the honest fallback when the build cannot prove what it was cut from.
    """
    ref = pinned_ref(revision)
    if not ref:
        return help_topics.published_url(topic)
    repository = help_topics.DOCS_URL.rsplit("/blob/", 1)[0]
    return f"{repository}/blob/{ref}/docs/{topic.filename}"


# ---------------------------------------------------------------------------
# Locating the bundle, independent of the working directory
# ---------------------------------------------------------------------------


def candidate_bundle_roots() -> list[Path]:
    """Directories that may carry the guides, most specific first.

    Every candidate is derived from this file's location or from the running
    executable -- never from the current working directory, which a shortcut or
    a service can set to anything. The resolver tries each in turn, so one code
    path serves a source checkout, a PyInstaller bundle and a PyOxidizer bundle.
    """
    candidates: list[Path] = []
    # Each root is a directory that *contains* a help/ staging tree or a docs/
    # directory -- _locate appends those subdirectories, so a root is the parent
    # of the bundle, never the bundle directory itself. A source checkout offers
    # the staging parent (build/, holding help/) when the packaging tool has run,
    # then the repository root (holding docs/).
    package_root = Path(__file__).resolve().parent.parent
    candidates.append(package_root / "build")
    candidates.append(package_root)
    # PyInstaller: sys._MEIPASS is the bundle's resource directory (the
    # ``_internal`` folder in onedir mode).
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass))
    # PyOxidizer and other frozen layouts: next to the executable, and the macOS
    # .app ``Contents/Resources`` the packaging config places the payload in.
    try:
        exe_dir = Path(sys.executable).resolve().parent
    except (OSError, RuntimeError):
        exe_dir = None
    if exe_dir is not None:
        candidates.append(exe_dir)
        if exe_dir.name == "MacOS":
            candidates.append(exe_dir.parent / "Resources")
        candidates.append(exe_dir.parent / "Resources")
    # De-duplicate while keeping order.
    seen: set[Path] = set()
    unique: list[Path] = []
    for candidate in candidates:
        if candidate not in seen:
            seen.add(candidate)
            unique.append(candidate)
    return unique


# ---------------------------------------------------------------------------
# Resolving topics offline
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Diagnostic:
    """A resource the bundle should carry but does not, with the reason why."""

    path: str
    reason: str

    def render(self) -> str:
        return f"{self.path}: {self.reason}"


@dataclass(frozen=True)
class TopicResolution:
    """What resolving one topic offline found.

    ``document`` is the guide file itself, ``None`` when this build does not
    carry it; ``dependencies`` are the other files the topic's closure needs.
    ``diagnostics`` lists what is missing or fails its hash check, and
    ``fallback_url`` is the explicit online location pinned to the release --
    opened only when the reader chooses it, never fetched by the resolver.
    """

    topic: help_topics.HelpTopic
    document: Path | None
    dependencies: tuple[Path, ...]
    diagnostics: tuple[Diagnostic, ...]
    fallback_url: str

    @property
    def ok(self) -> bool:
        """Whether the topic's guide resolved locally with nothing missing."""
        return self.document is not None and not self.diagnostics


class BundleResolver:
    """Resolve help topics against a bundle, offline and independent of cwd.

    The resolver locates the first root that carries a usable bundle -- a staged
    ``help/`` tree with a manifest (a packaged build), or a source checkout's
    ``docs/`` directory -- and answers every topic from it. In a packaged build
    the manifest is read from the bundle and each file's hash is verified; in a
    source checkout the manifest is built on the fly from ``docs/``, which is by
    construction consistent, so the same resolution code serves both.
    """

    def __init__(self, roots: Iterable[Path] | None = None) -> None:
        self._roots = [Path(root) for root in roots] if roots is not None else candidate_bundle_roots()
        self.docs_dir: Path | None = None
        self._manifest: HelpManifest | None = None
        self._packaged = False
        self._locate()

    @classmethod
    def at(cls, help_dir: Path) -> BundleResolver:
        """A resolver over one known staged ``help/`` directory, skipping discovery.

        Discovery (:meth:`__init__`) searches candidate roots for a ``help/``
        tree; a tool that has just staged a bundle knows exactly where it put
        it and should not have to rely on the directory being named ``help``
        under a particular parent. A directory that is not a staged bundle
        answers a resolver with ``found`` false; a manifest that is present but
        unreadable raises ``ValueError``, so a caller that just wrote one fails
        loudly rather than resolving against a half-read file.
        """
        resolver = cls(roots=[])
        help_dir = Path(help_dir)
        manifest_path = help_dir / MANIFEST_FILENAME
        staged_docs = help_dir / DOCS_SUBDIR
        if manifest_path.is_file() and staged_docs.is_dir():
            resolver._manifest = read_manifest(manifest_path)  # noqa: SLF001 - same class
            resolver.docs_dir = staged_docs
            resolver._packaged = True  # noqa: SLF001 - same class
        return resolver

    def _locate(self) -> None:
        for root in self._roots:
            manifest_path = root / BUNDLE_DIRNAME / MANIFEST_FILENAME
            staged_docs = root / BUNDLE_DIRNAME / DOCS_SUBDIR
            if manifest_path.is_file() and staged_docs.is_dir():
                try:
                    self._manifest = read_manifest(manifest_path)
                except ValueError:
                    log.warning("Ignoring an unreadable help manifest at %s", manifest_path)
                    continue
                self.docs_dir = staged_docs
                self._packaged = True
                return
            source_docs = root / "docs"
            if source_docs.is_dir() and any((source_docs / topic.filename).is_file() for topic in help_topics.TOPICS):
                self.docs_dir = source_docs
                self._packaged = False
                return

    @property
    def packaged(self) -> bool:
        """Whether the resolver found a staged bundle rather than a source checkout."""
        return self._packaged

    @property
    def found(self) -> bool:
        """Whether any root carried a usable bundle."""
        return self.docs_dir is not None

    @property
    def manifest(self) -> HelpManifest | None:
        """The manifest, built from the source docs when the bundle carries none."""
        if self._manifest is None and self.docs_dir is not None:
            self._manifest = build_manifest(
                self.docs_dir,
                help_topics.TOPICS,
                version=application_version(),
                revision=source_revision(),
            )
        return self._manifest

    def resolve_topic(self, topic_id: str) -> TopicResolution | None:
        """Resolve *topic_id* offline, or answer ``None`` for an unknown id.

        Every file the topic's closure needs is checked against the bundle: a
        file that is absent, or whose bytes no longer match the manifest's hash,
        becomes a :class:`Diagnostic` rather than a silent gap in the page.
        """
        topic = help_topics.help_topic(topic_id)
        if topic is None:
            log.warning("No guide is installed for help topic %r", topic_id)
            return None
        manifest = self.manifest
        revision = manifest.revision if manifest is not None else ""
        fallback = pinned_published_url(topic, revision)
        if manifest is None or self.docs_dir is None:
            diagnostic = Diagnostic(topic.filename, "no help bundle was found in this build")
            return TopicResolution(topic, None, (), (diagnostic,), fallback)

        document: Path | None = None
        dependencies: list[Path] = []
        diagnostics: list[Diagnostic] = []
        for entry in manifest.entries_for_topic(topic.id):
            path = self.docs_dir / entry.path
            if not path.is_file():
                diagnostics.append(Diagnostic(entry.path, "listed in the manifest but missing from the bundle"))
                continue
            if self._packaged and _sha256(path) != entry.sha256:
                diagnostics.append(Diagnostic(entry.path, "does not match the manifest's hash"))
                continue
            if entry.path == topic.filename:
                document = path
            else:
                dependencies.append(path)
        if document is None and not any(d.path == topic.filename for d in diagnostics):
            diagnostics.append(Diagnostic(topic.filename, "the topic's guide is not in the manifest"))
        return TopicResolution(topic, document, tuple(dependencies), tuple(diagnostics), fallback)

    def resolve_all(self) -> list[TopicResolution]:
        """Resolve every landing topic, in :data:`help_topics.TOPICS` order."""
        resolutions: list[TopicResolution] = []
        for topic in help_topics.help_topics():
            resolution = self.resolve_topic(topic.id)
            if resolution is not None:
                resolutions.append(resolution)
        return resolutions

    def carries(self, path: Path) -> bool:
        """Whether *path* is carried by this bundle with intact bytes.

        The verdict cross-document navigation needs (#1224): a file outside the
        bundle's docs directory, absent, or -- in a packaged build -- unlisted
        or no longer matching the manifest's hash is not carried, so a guide the
        manifest rejects cannot be opened through another guide's link either.
        A source checkout carries what its docs directory holds, which is what
        its on-the-fly manifest describes.
        """
        if self.docs_dir is None:
            return False
        candidate = Path(path)
        try:
            relative = candidate.resolve().relative_to(self.docs_dir.resolve())
        except (OSError, RuntimeError, ValueError):
            return False
        if not candidate.is_file():
            return False
        if not self._packaged:
            return True
        manifest = self.manifest
        if manifest is None:
            return False
        entry = manifest.entry_for(relative.as_posix())
        return entry is not None and _sha256(candidate) == entry.sha256

    def diagnostics(self) -> list[Diagnostic]:
        """Every missing or mismatched resource across all landing topics."""
        found: list[Diagnostic] = []
        for resolution in self.resolve_all():
            found.extend(resolution.diagnostics)
        return found


__all__ = [
    "BUNDLE_DIRNAME",
    "DOCS_SUBDIR",
    "FORMAT_VERSION",
    "IMAGE_SUFFIXES",
    "KIND_ASSET",
    "KIND_DOCUMENT",
    "KIND_IMAGE",
    "MANIFEST_FILENAME",
    "BundleResolver",
    "Diagnostic",
    "HelpManifest",
    "ManifestEntry",
    "TopicResolution",
    "application_version",
    "build_manifest",
    "candidate_bundle_roots",
    "manifest_json",
    "pinned_published_url",
    "pinned_ref",
    "read_manifest",
    "source_revision",
    "stage_bundle",
    "write_manifest",
]
