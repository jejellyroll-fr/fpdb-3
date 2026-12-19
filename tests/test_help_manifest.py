"""The offline help bundle a packaged build carries (#1128).

The Help Center epic (#1126) promises that a guide opens with no checkout and no
network. #1127 renders one and #1129 checks its links; these cases pin the
packaging half: the manifest records what a release bundles (version, revision,
relative paths, hashes), the staging tree matches it byte for byte, and the
resolver finds it from a source checkout or a packaged layout independent of the
working directory -- reporting what is missing and naming the pinned online
fallback rather than silently showing a gap.

The fixture tree (``tests/fixtures/help_manifest/docs``) uses the real topic
filenames with a small, explicit dependency graph: a cycle, a developer-reference
chain, shared images and the references a manifest must not bundle (remote,
same-page anchor, escaping path).
"""

from __future__ import annotations

import ast
import json
import shutil
import sys
from pathlib import Path

import pytest

from fpdb_3_legacy import help_links, help_manifest
from tools.build_help_manifest import main as tool_main

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "help_manifest"
DOCS = FIXTURES / "docs"
REPO = Path(__file__).resolve().parents[1]

VERSION = "3.11.1"
REVISION = "v3.11.1-4-g574e7de"


def _manifest(docs: Path = DOCS, *, revision: str = REVISION) -> help_manifest.HelpManifest:
    return help_manifest.build_manifest(docs, help_links.TOPICS, version=VERSION, revision=revision)


def _stage(manifest: help_manifest.HelpManifest, root: Path, docs: Path = DOCS) -> Path:
    """Stage *manifest* under ``root/build/help``; return the resolver root.

    The returned directory is the one passed to :class:`BundleResolver`: it
    carries the ``help/`` tree, so the staged guides sit at
    ``<returned>/help/docs/``.
    """
    output = root / "build" / help_manifest.BUNDLE_DIRNAME
    help_manifest.stage_bundle(manifest, docs, output)
    return output.parent


def _staged_docs(resolver_root: Path) -> Path:
    """The directory the staged guide files were copied into."""
    return resolver_root / help_manifest.BUNDLE_DIRNAME / help_manifest.DOCS_SUBDIR


# ---------------------------------------------------------------------------
# Building the manifest from the dependency graph
# ---------------------------------------------------------------------------


def test_every_reachable_file_is_recorded_with_its_hash() -> None:
    manifest = _manifest()
    paths = {entry.path for entry in manifest.entries}
    # The six guides, four developer references and two images -- nothing else.
    assert paths == {
        "filters.md",
        "hud-stats-guide.md",
        "filter-model.md",
        "query-engine.md",
        "research-quick-start.md",
        "research-omaha.md",
        "hud-dynamic-guide.md",
        "dynamic-panels.md",
        "fair-play.md",
        "session-guard.md",
        "images/filters.png",
        "images/reference-huds/dynamic.png",
    }
    for entry in manifest.entries:
        assert len(entry.sha256) == 64, entry.path
        assert entry.sha256 == help_manifest._sha256(DOCS / entry.path)  # noqa: SLF001 - test fixture


def test_the_manifest_records_version_revision_and_topic_order() -> None:
    manifest = _manifest()
    assert manifest.version == VERSION
    assert manifest.revision == REVISION
    assert manifest.topics == tuple(topic.id for topic in help_links.TOPICS)
    assert manifest.format == help_manifest.FORMAT_VERSION


def test_only_the_user_guides_are_on_the_landing_page() -> None:
    """Developer references are bundled but never offered as a landing topic.

    A reader must not be dropped into engine vocabulary: ``query-engine.md`` is
    reachable *through* the guides, so it ships as a dependency, but the landing
    page lists only what a screen's Help button opens.
    """
    manifest = _manifest()
    landing = {entry.path for entry in manifest.landing_entries()}
    assert landing == {topic.filename for topic in help_links.TOPICS}
    developer = {entry.path for entry in manifest.entries if not entry.landing}
    assert "query-engine.md" in developer
    assert "filter-model.md" in developer


def test_a_shared_dependency_names_every_topic_that_reaches_it() -> None:
    manifest = _manifest()
    query_engine = manifest.entry_for("query-engine.md")
    assert query_engine is not None
    # Reached from filters (through filter-model.md), from research directly and
    # from research-omaha through the quick start.
    assert query_engine.topics == ("filters", "research", "research-omaha")
    assert query_engine.kind == help_manifest.KIND_DOCUMENT
    assert not query_engine.landing


def test_a_dependency_chain_is_followed_transitively() -> None:
    """filters -> filter-model -> query-engine: a dependency can have dependencies."""
    manifest = _manifest()
    filters_entries = {entry.path for entry in manifest.entries_for_topic("filters")}
    assert "filter-model.md" in filters_entries
    assert "query-engine.md" in filters_entries


def test_a_reference_cycle_terminates() -> None:
    """research-quick-start <-> research-omaha must not loop the walk forever."""
    manifest = _manifest()
    assert manifest.entry_for("research-quick-start.md") is not None
    assert manifest.entry_for("research-omaha.md") is not None


def test_images_are_collected_and_classified() -> None:
    manifest = _manifest()
    image = manifest.entry_for("images/reference-huds/dynamic.png")
    assert image is not None
    assert image.kind == help_manifest.KIND_IMAGE
    # Reached from hud-dynamic directly and from fair-play through its guide.
    assert image.topics == ("fair-play", "hud-dynamic")


def test_references_that_are_not_bundleable_are_excluded() -> None:
    """Remote, same-page anchor and escaping paths are never bundled.

    ``filters.md`` names all three; none may appear in the manifest, and the
    escaping path must not pull a file from outside the docs directory in.
    """
    manifest = _manifest()
    paths = {entry.path for entry in manifest.entries}
    assert not any(path.startswith("http") for path in paths)
    assert not any("outside" in path for path in paths)
    assert all(not Path(path).is_absolute() for path in paths)
    assert all(".." not in Path(path).parts for path in paths)


def test_entries_are_sorted_by_relative_path() -> None:
    manifest = _manifest()
    paths = [entry.path for entry in manifest.entries]
    assert paths == sorted(paths)


# ---------------------------------------------------------------------------
# Deterministic serialization
# ---------------------------------------------------------------------------


def test_two_builds_over_the_same_source_are_byte_identical() -> None:
    first = help_manifest.manifest_json(_manifest())
    second = help_manifest.manifest_json(_manifest())
    assert first == second


def test_the_manifest_round_trips_through_json(tmp_path: Path) -> None:
    manifest = _manifest()
    path = help_manifest.write_manifest(manifest, tmp_path / "manifest.json")
    assert help_manifest.read_manifest(path) == manifest


def test_the_json_has_no_timestamp_and_sorted_keys(tmp_path: Path) -> None:
    path = help_manifest.write_manifest(_manifest(), tmp_path / "manifest.json")
    text = path.read_text(encoding="utf-8")
    data = json.loads(text)
    assert set(data) == {"format", "version", "revision", "topics", "entries"}
    # Sorted keys: the serialized form lists them alphabetically at every level.
    assert text.index('"entries"') < text.index('"format"') < text.index('"revision"')


def test_a_malformed_manifest_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "manifest.json"
    path.write_text("not json", encoding="utf-8")
    with pytest.raises(ValueError, match="not a readable help manifest"):
        help_manifest.read_manifest(path)
    path.write_text(json.dumps({"version": "1"}), encoding="utf-8")
    with pytest.raises(ValueError, match="not a help manifest"):
        help_manifest.read_manifest(path)


def test_a_newer_format_is_rejected(tmp_path: Path) -> None:
    data = _manifest().to_dict()
    data["format"] = help_manifest.FORMAT_VERSION + 1
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="newer than this build understands"):
        help_manifest.read_manifest(path)


# ---------------------------------------------------------------------------
# Staging a self-contained bundle
# ---------------------------------------------------------------------------


def test_the_staged_tree_contains_exactly_the_manifest_files(tmp_path: Path) -> None:
    manifest = _manifest()
    output = help_manifest.stage_bundle(manifest, DOCS, tmp_path / "build" / "help")
    staged = {path.relative_to(output).as_posix() for path in output.rglob("*") if path.is_file()}
    expected = {f"{help_manifest.DOCS_SUBDIR}/{entry.path}" for entry in manifest.entries}
    expected.add(help_manifest.MANIFEST_FILENAME)
    assert staged == expected


def test_the_staged_tree_is_outside_the_authoring_docs(tmp_path: Path) -> None:
    """Generated output lives in build/, never in docs/ (the authoring source)."""
    output = help_manifest.stage_bundle(_manifest(), DOCS, tmp_path / "build" / "help")
    assert DOCS not in output.parents
    assert output.name == help_manifest.BUNDLE_DIRNAME


def test_staging_replaces_a_previous_tree(tmp_path: Path) -> None:
    output = tmp_path / "build" / "help"
    help_manifest.stage_bundle(_manifest(), DOCS, output)
    stale = output / help_manifest.DOCS_SUBDIR / "stale.md"
    stale.write_text("old", encoding="utf-8")
    help_manifest.stage_bundle(_manifest(), DOCS, output)
    assert not stale.exists()


# ---------------------------------------------------------------------------
# Resolving topics offline, independent of the working directory
# ---------------------------------------------------------------------------


def test_a_packaged_bundle_resolves_all_topics_offline(tmp_path: Path) -> None:
    resolver_root = _stage(_manifest(), tmp_path)
    resolver = help_manifest.BundleResolver([resolver_root])
    assert resolver.found
    assert resolver.packaged
    resolutions = resolver.resolve_all()
    assert [resolution.topic.id for resolution in resolutions] == [topic.id for topic in help_links.TOPICS]
    for resolution in resolutions:
        assert resolution.ok, resolution.topic.id
        assert resolution.document is not None and resolution.document.is_file()
        assert not resolution.diagnostics


def test_resolution_does_not_depend_on_the_working_directory(tmp_path: Path, monkeypatch) -> None:  # pylint: disable=unused-argument  # monkeypatch is the fixture that performs the chdir
    resolver_root = _stage(_manifest(), tmp_path)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    resolver = help_manifest.BundleResolver([resolver_root])
    resolution = resolver.resolve_topic("filters")
    assert resolution is not None and resolution.ok


def test_a_missing_dependency_is_reported_with_its_topic(tmp_path: Path) -> None:
    resolver_root = _stage(_manifest(), tmp_path)
    (_staged_docs(resolver_root) / "query-engine.md").unlink()
    resolver = help_manifest.BundleResolver([resolver_root])
    # query-engine.md is reached from three topics; each must report it.
    for topic_id in ("filters", "research", "research-omaha"):
        resolution = resolver.resolve_topic(topic_id)
        assert resolution is not None
        assert not resolution.ok
        assert any("query-engine.md" in diagnostic.path for diagnostic in resolution.diagnostics)
    # A topic that does not depend on it still resolves cleanly.
    assert resolver.resolve_topic("fair-play").ok  # type: ignore[union-attr]


def test_a_file_whose_hash_no_longer_matches_is_reported(tmp_path: Path) -> None:
    resolver_root = _stage(_manifest(), tmp_path)
    (_staged_docs(resolver_root) / "filters.md").write_text("# tampered\n", encoding="utf-8")
    resolver = help_manifest.BundleResolver([resolver_root])
    resolution = resolver.resolve_topic("filters")
    assert resolution is not None
    assert not resolution.ok
    assert any("hash" in diagnostic.reason for diagnostic in resolution.diagnostics)


def test_a_source_checkout_resolves_without_a_staged_manifest(tmp_path: Path) -> None:
    """A source checkout has docs/ but no generated bundle; it still resolves."""
    shutil.copytree(DOCS, tmp_path / "docs")
    resolver = help_manifest.BundleResolver([tmp_path])
    assert resolver.found
    assert not resolver.packaged
    for resolution in resolver.resolve_all():
        assert resolution.ok, resolution.topic.id


def test_no_bundle_anywhere_reports_the_topic_and_the_moving_fallback(tmp_path: Path) -> None:
    resolver = help_manifest.BundleResolver([tmp_path / "empty"])
    assert not resolver.found
    resolution = resolver.resolve_topic("filters")
    assert resolution is not None
    assert resolution.document is None
    assert not resolution.ok
    assert any("no help bundle" in diagnostic.reason for diagnostic in resolution.diagnostics)
    # With no manifest there is no revision to pin, so the fallback is the
    # moving published URL -- the honest answer when nothing can be proven.
    assert resolution.fallback_url == help_links.published_url(resolution.topic)


def test_an_unknown_topic_is_not_resolved(tmp_path: Path) -> None:
    resolver_root = _stage(_manifest(), tmp_path)
    resolver = help_manifest.BundleResolver([resolver_root])
    assert resolver.resolve_topic("no-such-topic") is None


def test_a_resolver_can_point_at_a_known_staged_directory(tmp_path: Path) -> None:
    """A tool that just staged a bundle need not rely on discovery finding it.

    ``BundleResolver.at`` takes the staged ``help/`` directory itself, so the
    packaging tool's ``--check`` works whatever the output directory is called.
    """
    output = help_manifest.stage_bundle(_manifest(), DOCS, tmp_path / "any-name")
    resolver = help_manifest.BundleResolver.at(output)
    assert resolver.found
    assert resolver.packaged
    assert resolver.resolve_topic("filters").ok  # type: ignore[union-attr]
    # A directory that is not a staged bundle answers found=False.
    assert not help_manifest.BundleResolver.at(tmp_path / "empty").found


def test_an_unreadable_manifest_is_skipped_for_the_next_root(tmp_path: Path) -> None:
    """A corrupt staged manifest must not hide a valid source checkout behind it."""
    bad_root = tmp_path / "bad"
    bad_manifest = bad_root / help_manifest.BUNDLE_DIRNAME / help_manifest.MANIFEST_FILENAME
    bad_manifest.parent.mkdir(parents=True)
    bad_manifest.write_text("not json", encoding="utf-8")
    (bad_root / help_manifest.BUNDLE_DIRNAME / help_manifest.DOCS_SUBDIR).mkdir()
    good_root = tmp_path / "good"
    shutil.copytree(DOCS, good_root / "docs")
    resolver = help_manifest.BundleResolver([bad_root, good_root])
    assert resolver.found
    assert not resolver.packaged
    assert resolver.resolve_topic("filters").ok  # type: ignore[union-attr]


# ---------------------------------------------------------------------------
# The pinned online fallback
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("revision", "expected"),
    [
        ("v3.11.1-4-g574e7de", "574e7de"),  # a describe string pins the commit
        ("v3.11.1-4-g574e7de-dirty", "574e7de"),  # a modified tree still names its commit
        ("574e7de", "574e7de"),  # a bare commit is already a ref
        ("v3.11.1", "v3.11.1"),  # an exact tag is a usable ref
        ("", ""),  # nothing to pin
    ],
)
def test_the_pinned_ref_is_a_commit_or_a_tag(revision: str, expected: str) -> None:
    assert help_manifest.pinned_ref(revision) == expected


def test_the_fallback_url_is_pinned_to_the_recorded_revision() -> None:
    topic = help_links.help_topic("filters")
    assert topic is not None
    url = help_manifest.pinned_published_url(topic, REVISION)
    assert url == f"https://github.com/jejellyroll-fr/fpdb-3/blob/574e7de/docs/{topic.filename}"
    assert "/development/" not in url


def test_the_fallback_url_uses_the_moving_branch_when_nothing_is_pinned() -> None:
    topic = help_links.help_topic("filters")
    assert topic is not None
    assert help_manifest.pinned_published_url(topic, "") == help_links.published_url(topic)


def test_a_resolution_carries_the_pinned_fallback(tmp_path: Path) -> None:
    resolver_root = _stage(_manifest(), tmp_path)
    resolver = help_manifest.BundleResolver([resolver_root])
    resolution = resolver.resolve_topic("filters")
    assert resolution is not None
    assert "/blob/574e7de/" in resolution.fallback_url


# ---------------------------------------------------------------------------
# Locating the bundle
# ---------------------------------------------------------------------------


def test_candidate_roots_are_derived_without_the_working_directory(tmp_path: Path, monkeypatch) -> None:  # pylint: disable=unused-argument  # monkeypatch performs the chdir
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    roots = help_manifest.candidate_bundle_roots()
    assert roots, "at least the source-checkout candidates are always present"
    assert all(Path(root).is_absolute() for root in roots)
    # The source checkout's own root is always a candidate, wherever cwd is.
    assert REPO in roots or any(REPO in Path(root).parents for root in roots)


def test_candidate_roots_include_the_pyinstaller_resource_dir(monkeypatch, tmp_path: Path) -> None:  # pylint: disable=unused-argument  # monkeypatch sets _MEIPASS
    fake_meipass = tmp_path / "_internal"
    fake_meipass.mkdir()
    monkeypatch.setattr(sys, "_MEIPASS", str(fake_meipass), raising=False)
    assert fake_meipass in help_manifest.candidate_bundle_roots()


def test_source_revision_answers_empty_when_frozen(monkeypatch) -> None:  # pylint: disable=unused-argument  # monkeypatch marks the build frozen
    monkeypatch.setattr(sys, "frozen", "pyoxidizer", raising=False)
    assert help_manifest.source_revision(REPO) == ""


def test_source_revision_describes_the_checkout() -> None:
    revision = help_manifest.source_revision(REPO)
    if shutil.which("git") is None:
        assert revision == ""
    else:
        assert revision, "the repository checkout can always be described"


def test_default_discovery_finds_a_staged_bundle_as_packaged(tmp_path: Path, monkeypatch) -> None:  # pylint: disable=unused-argument  # monkeypatch derives the default roots
    """A staged ``build/help`` must be discovered as a packaged bundle, not source.

    Regression (#1128 review): the default roots listed the staging directory
    itself (``build/help``) rather than its parent (``build``), so discovery
    looked for ``build/help/help/manifest.json``, missed the real manifest and
    fell through to treating ``build/help/docs`` as source docs -- packaged
    False, hashes never verified, the recorded release revision lost.
    """
    pkg = tmp_path / "pkg"
    # Derive the default roots from a fake checkout rooted at pkg.
    monkeypatch.setattr(help_manifest, "__file__", str(pkg / "fpdb_3_legacy" / "help_manifest.py"))
    help_manifest.stage_bundle(_manifest(), DOCS, pkg / "build" / "help")

    resolver = help_manifest.BundleResolver()  # default discovery, no roots argument
    assert resolver.found
    assert resolver.packaged is True
    assert resolver.docs_dir is not None
    assert resolver.docs_dir.resolve() == (pkg / "build" / "help" / "docs").resolve()

    # Hash verification only happens in packaged mode: tamper a staged file and
    # expect a diagnostic rather than silent acceptance.
    (pkg / "build" / "help" / "docs" / "filters.md").write_text("# tampered\n", encoding="utf-8")
    tampered = help_manifest.BundleResolver().resolve_topic("filters")
    assert tampered is not None and not tampered.ok
    assert any("hash" in diagnostic.reason for diagnostic in tampered.diagnostics)


# ---------------------------------------------------------------------------
# The repository's own guides
# ---------------------------------------------------------------------------


def test_the_repository_guides_build_a_complete_manifest() -> None:
    """The real docs/ tree resolves every topic with its dependencies."""
    manifest = help_manifest.build_manifest(REPO / "docs", help_links.TOPICS, version=VERSION, revision=REVISION)
    assert {entry.path for entry in manifest.landing_entries()} == {topic.filename for topic in help_links.TOPICS}
    # Every landing topic's guide and its whole closure are present and hashed.
    for topic in help_links.TOPICS:
        entries = manifest.entries_for_topic(topic.id)
        assert any(entry.path == topic.filename for entry in entries), topic.id
        for entry in entries:
            assert (REPO / "docs" / entry.path).is_file(), entry.path


def test_the_repository_guides_resolve_offline_from_a_staged_bundle(tmp_path: Path) -> None:
    manifest = help_manifest.build_manifest(REPO / "docs", help_links.TOPICS, version=VERSION, revision=REVISION)
    resolver_root = _stage(manifest, tmp_path, docs=REPO / "docs")
    resolver = help_manifest.BundleResolver([resolver_root])
    assert not resolver.diagnostics()
    for resolution in resolver.resolve_all():
        assert resolution.ok, resolution.topic.id


def test_the_real_guides_keep_developer_references_off_the_landing_page() -> None:
    manifest = help_manifest.build_manifest(REPO / "docs", help_links.TOPICS, version=VERSION, revision=REVISION)
    landing = {entry.path for entry in manifest.landing_entries()}
    # The technical references beside the guides are bundled but not landing topics.
    assert "query-engine.md" not in landing
    assert "dynamic-panels.md" not in landing


# ---------------------------------------------------------------------------
# The packaging tool
# ---------------------------------------------------------------------------


def test_the_tool_stages_a_bundle_and_checks_it(tmp_path: Path, capsys) -> None:  # pylint: disable=unused-argument  # capsys captures the tool's report
    output = tmp_path / "build" / "help"
    result = tool_main(
        [
            "--docs",
            str(DOCS),
            "--output",
            str(output),
            "--revision",
            REVISION,
            "--version",
            VERSION,
            "--check",
        ]
    )
    assert result == 0
    assert (output / help_manifest.MANIFEST_FILENAME).is_file()
    # The tool's own --check resolves the staged tree directly; so does .at().
    assert not help_manifest.BundleResolver.at(output).diagnostics()


def test_the_tool_check_fails_when_a_guide_is_missing_from_the_source(tmp_path: Path, capsys) -> None:  # pylint: disable=unused-argument  # capsys captures the tool's report
    """A topic whose guide is absent cannot resolve; --check must say so.

    The manifest still lists the topic id, so the gap is caught at resolve time
    rather than shipping a build whose Help button opens nothing.
    """
    docs = tmp_path / "docs"
    shutil.copytree(DOCS, docs)
    (docs / "filters.md").unlink()
    output = tmp_path / "build" / "help"
    result = tool_main(["--docs", str(docs), "--output", str(output), "--revision", REVISION, "--check"])
    assert result == 1
    assert "filters.md" in capsys.readouterr().err


def test_the_tool_rejects_a_missing_docs_directory(tmp_path: Path) -> None:
    assert tool_main(["--docs", str(tmp_path / "nope"), "--output", str(tmp_path / "out")]) == 2


# ---------------------------------------------------------------------------
# Import hygiene
# ---------------------------------------------------------------------------


def test_reading_the_manifest_module_does_not_pull_in_qt() -> None:
    """The manifest is read by packaging tools and tests with no desktop (#1127).

    Same rule ``help_links`` keeps: no direct Qt import and no import of the
    reader, so a headless packaging step never needs a display.
    """
    source = Path(help_manifest.__file__).read_text(encoding="utf-8")
    module = ast.parse(source, filename=str(help_manifest.__file__))

    imported: set[str] = set()
    for node in module.body:
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)

    assert "PySide6" not in imported, "a Qt import at module level breaks the non-GUI import path"
    assert "help_reader" not in imported, "the window must stay lazily imported"
    assert "loggingFpdb" not in imported, "the heavy logging chain stays out of a packaging tool"


# ---------------------------------------------------------------------------
# Carry verdicts for cross-document navigation (#1224)
# ---------------------------------------------------------------------------


def test_carries_accepts_a_staged_file_with_intact_bytes(tmp_path: Path) -> None:
    root = _stage(_manifest(), tmp_path)
    resolver = help_manifest.BundleResolver.at(root / help_manifest.BUNDLE_DIRNAME)
    assert resolver.carries(_staged_docs(root) / "filters.md")


def test_carries_rejects_a_staged_file_whose_bytes_changed(tmp_path: Path) -> None:
    root = _stage(_manifest(), tmp_path)
    resolver = help_manifest.BundleResolver.at(root / help_manifest.BUNDLE_DIRNAME)
    tampered = _staged_docs(root) / "filters.md"
    tampered.write_text(tampered.read_text(encoding="utf-8") + "\ntampered after staging\n", encoding="utf-8")
    assert not resolver.carries(tampered)


def test_carries_rejects_a_file_the_manifest_does_not_list(tmp_path: Path) -> None:
    root = _stage(_manifest(), tmp_path)
    resolver = help_manifest.BundleResolver.at(root / help_manifest.BUNDLE_DIRNAME)
    unlisted = _staged_docs(root) / "unlisted.md"
    unlisted.write_text("# Unlisted\n", encoding="utf-8")
    assert not resolver.carries(unlisted)


def test_carries_rejects_paths_outside_the_bundle_and_missing_files(tmp_path: Path) -> None:
    root = _stage(_manifest(), tmp_path)
    resolver = help_manifest.BundleResolver.at(root / help_manifest.BUNDLE_DIRNAME)
    outside = tmp_path / "elsewhere.md"
    outside.write_text("# Elsewhere\n", encoding="utf-8")
    assert not resolver.carries(outside)
    assert not resolver.carries(_staged_docs(root) / "absent.md")


def test_carries_answers_false_when_no_bundle_was_found(tmp_path: Path) -> None:
    resolver = help_manifest.BundleResolver(roots=[tmp_path])
    assert not resolver.found
    assert not resolver.carries(tmp_path / "docs" / "filters.md")


def test_carries_in_a_source_checkout_follows_the_docs_directory(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    guide = docs / "filters.md"
    guide.write_text("# Filters\n", encoding="utf-8")
    resolver = help_manifest.BundleResolver(roots=[tmp_path])
    assert resolver.found and not resolver.packaged
    assert resolver.carries(guide)
    assert not resolver.carries(docs / "absent.md")
    assert not resolver.carries(tmp_path / "outside.md")
