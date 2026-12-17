"""The Markdown reference checker (#1129).

The fixtures under ``tests/fixtures/docs_links`` hold both the honoured references
and the broken ones on purpose, so each rule of the checker is a case rather than a
sentence: a missing file, a missing section, a missing same-page anchor, a path that
escapes the root, an absolute path, an unsupported scheme, an anchor asked of a
non-Markdown file, a directory, an encoded space, an accented heading and a remote
reference that must never be fetched.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tools import check_docs_links as checker

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "docs_links"


@pytest.fixture
def temporary_repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A throwaway repository, so a page written by the test is inside its own root."""
    monkeypatch.setattr(checker, "ROOT", tmp_path.resolve())
    return tmp_path


@pytest.fixture
def fixture_root(monkeypatch: pytest.MonkeyPatch) -> None:
    """Treat the fixture tree as the repository, so its boundaries are the ones checked."""
    monkeypatch.setattr(checker, "ROOT", FIXTURES.resolve())


def _problems(name: str, *, strict: bool = False) -> list[str]:
    return [problem.reason for problem in checker.check_files([FIXTURES / name], strict=strict)]


def _targets(name: str, *, strict: bool = False) -> list[str]:
    return [problem.target for problem in checker.check_files([FIXTURES / name], strict=strict)]


class TestTheSlugRule:
    """A heading's anchor, as a Markdown reader writes it."""

    @pytest.mark.parametrize(
        ("heading", "anchor"),
        [
            ("A guide", "a-guide"),
            ("A section with punctuation!", "a-section-with-punctuation"),
            ("Une section accentuée", "une-section-accentuée"),
            ("`code` and _underscores_", "code-and-_underscores_"),
            ("Fair play: rooms", "fair-play-rooms"),
            ("  Trailing spaces  ", "trailing-spaces"),
            ("1. Numbers stay", "1-numbers-stay"),
        ],
    )
    def test_a_heading_becomes_the_anchor_a_reader_generates(self, heading: str, anchor: str) -> None:
        assert checker.slugify(heading) == anchor

    def test_a_repeated_heading_is_numbered_as_the_reader_numbers_it(self, tmp_path: Path) -> None:
        page = tmp_path / "repeated.md"
        page.write_text("# Notes\n\n## Notes\n\n### Notes\n", encoding="utf-8")

        assert checker.anchors_of(page) == {"notes", "notes-1", "notes-2"}

    def test_a_heading_keeps_its_inline_code_in_the_anchor(self, tmp_path: Path) -> None:
        """``### Hand strength (`strength`)`` anchors on the word, as a reader writes it."""
        page = tmp_path / "coded.md"
        page.write_text("### Hand strength (`strength`) — four-card Omaha high\n", encoding="utf-8")

        assert "hand-strength-strength--four-card-omaha-high" in checker.anchors_of(page)

    def test_an_explicit_html_anchor_is_reachable(self, tmp_path: Path) -> None:
        page = tmp_path / "html.md"
        page.write_text('<a id="manual"></a>\n\n# Title\n', encoding="utf-8")

        assert "manual" in checker.anchors_of(page)


class TestHonouredReferences:
    """A guide whose every reference resolves stays quiet."""

    pytestmark = pytest.mark.usefixtures("fixture_root")

    def test_a_clean_page_has_no_problem(self) -> None:
        assert _problems("guide.md") == []

    def test_a_page_in_a_subdirectory_resolves_upwards(self) -> None:
        assert _problems("sub/child.md") == []

    def test_a_remote_reference_is_accepted_and_never_fetched(self) -> None:
        reasons = _problems("guide.md")

        assert all("remote" not in reason for reason in reasons)
        assert any(
            reference.target.startswith("https://") for reference in checker.references_in(FIXTURES / "guide.md")
        )

    def test_an_existing_directory_is_honoured_unless_strict(self) -> None:
        broken = FIXTURES / "broken.md"

        assert "sub" not in [problem.target for problem in checker.check_files([broken])]
        assert "sub" in [problem.target for problem in checker.check_files([broken], strict=True)]


class TestBrokenReferences:
    """Every way a reference can fail, one case each."""

    pytestmark = pytest.mark.usefixtures("fixture_root")

    def test_a_missing_file_is_reported_with_source_and_target(self) -> None:
        problems = checker.check_files([FIXTURES / "broken.md"])

        missing = next(problem for problem in problems if problem.target == "nowhere.md")
        assert "no such file" in missing.reason
        assert missing.line == 3
        assert missing.source.name == "broken.md"

    def test_a_missing_section_is_reported(self) -> None:
        assert any("no section anchored 'not-a-section' in sibling.md" in reason for reason in _problems("broken.md"))

    def test_a_missing_same_page_anchor_is_reported(self) -> None:
        assert any("no section anchored 'never-written'" in reason for reason in _problems("broken.md"))

    def test_a_reference_escaping_the_root_is_refused(self) -> None:
        assert any("resolves outside the repository" in reason for reason in _problems("broken.md"))

    def test_an_absolute_path_is_refused(self) -> None:
        assert any("absolute filesystem path" in reason for reason in _problems("broken.md"))

    def test_an_unsupported_scheme_is_refused(self) -> None:
        assert any("unsupported scheme 'file'" in reason for reason in _problems("broken.md"))

    def test_an_anchor_on_a_non_markdown_file_is_refused(self) -> None:
        assert any("an anchor was asked of a file that is not Markdown" in reason for reason in _problems("broken.md"))

    def test_a_missing_image_is_reported_like_a_link(self) -> None:
        assert "nowhere.png" in _targets("broken.md")

    def test_every_case_of_the_fixture_is_reported(self) -> None:
        """The fixture holds exactly these, so a rule that stops firing is visible."""
        assert sorted(_targets("broken.md")) == [
            "#never-written",
            "../../../outside.md",
            "/etc/passwd",
            "file:///etc/passwd",
            "nowhere.md",
            "nowhere.png",
            "picture.png#chunk",
            "sibling.md#not-a-section",
        ]


class TestWhatIsNotAReference:
    """Code is never a link, and a definition needs to look like a target."""

    pytestmark = pytest.mark.usefixtures("fixture_root")

    def test_a_link_inside_a_fenced_block_is_ignored(self, temporary_repository: Path) -> None:
        page = temporary_repository / "code.md"
        page.write_text("# Title\n\n```markdown\n[not a link](nowhere.md)\n```\n", encoding="utf-8")

        assert checker.check_files([page]) == []

    def test_a_link_written_inside_inline_code_is_not_a_reference(self, temporary_repository: Path) -> None:
        page = temporary_repository / "example.md"
        page.write_text("# Title\n\nIn `docs/` it is `[the cutoff](docs/x.md#...)`, an example.\n", encoding="utf-8")

        assert checker.check_files([page]) == []

    def test_a_reference_definition_is_checked(self, temporary_repository: Path) -> None:
        (temporary_repository / "sibling.md").write_text("# Sibling\n", encoding="utf-8")
        page = temporary_repository / "definitions.md"
        page.write_text("# Title\n\n[good]: sibling.md\n[bad]: nowhere.md\n", encoding="utf-8")

        targets = [problem.target for problem in checker.check_files([page])]
        assert targets == ["nowhere.md"]

    def test_a_bare_word_definition_is_not_a_reference(self, temporary_repository: Path) -> None:
        page = temporary_repository / "footnotes.md"
        page.write_text("# Title\n\n[note]: something\n", encoding="utf-8")

        assert checker.check_files([page]) == []


class TestTheRepositoryIsClean:
    """The pages this repository actually ships must pass the check."""

    def test_every_guide_in_the_repository_resolves(self) -> None:
        repository = Path(__file__).resolve().parent.parent
        files = list(checker.markdown_files([repository / "docs", repository / "README.md"]))

        assert files
        assert checker.check_files(files) == []
