"""Validation of caller-supplied inventory manifests."""

import pytest

from tools.wave10_corpus_inventory import (
    canonical_source_bytes,
    fixture_paths,
    inventory,
    read_manifest,
    validate_source_sha,
)


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"regression-test-files/cash/Draw/a.txt",
        b"regression-test-files/cash/Draw/a.txt\0\0",
        b"regression-test-files/../outside.txt\0",
        b"/regression-test-files/cash/Draw/a.txt\0",
        b"regression-test-files/cash/Draw/a.txt\0regression-test-files/cash/Draw/a.txt\0",
        b"regression-test-files/cash/Draw/\xff.txt\0",
        b"tests/fixtures/hands/Draw/C:\\a.txt\0",
        b"elsewhere/Draw/a.txt\0",
    ],
)
def test_invalid_manifest_is_rejected(raw):
    with pytest.raises(ValueError):
        read_manifest(raw)


@pytest.mark.parametrize("sha", ["HEAD", "", "a" * 39, "A" * 40, "g" * 40, None])
def test_invalid_source_sha_is_rejected(sha):
    with pytest.raises(ValueError):
        validate_source_sha(sha)


def test_partial_manifest_cannot_generate_inventory():
    raw = b"regression-test-files/cash/Draw/a.txt\0"
    assert fixture_paths(raw) == ["regression-test-files/cash/Draw/a.txt"]
    with pytest.raises(ValueError, match="missing required native"):
        list(inventory(raw))


def test_tracker_names_are_excluded_without_reading_files():
    raw = b"regression-test-files/cash/PT4/Draw/a.txt\0"
    assert fixture_paths(raw) == []


def test_text_fingerprints_are_independent_of_checkout_line_endings():
    assert canonical_source_bytes(b"first\r\nsecond\r\n") == canonical_source_bytes(b"first\nsecond\n")
    assert canonical_source_bytes(b"bare\rreturn") == b"bare\rreturn"
