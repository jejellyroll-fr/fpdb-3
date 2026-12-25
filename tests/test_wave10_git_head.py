"""Standard Git metadata layouts and fail-closed provenance checks."""

import pytest

from tools.wave10_git_head import read_head, validate_sha

A = "a" * 40
B = "b" * 40


def test_detached_loose_and_packed_head(tmp_path, monkeypatch):
    for key in ("GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE", "GIT_NAMESPACE"):
        monkeypatch.delenv(key, raising=False)
    git = tmp_path / ".git"
    git.mkdir()
    (git / "HEAD").write_text(A + "\n")
    assert read_head(tmp_path) == A
    (git / "HEAD").write_text("ref: refs/heads/topic\n")
    refs = git / "refs/heads"
    refs.mkdir(parents=True)
    (refs / "topic").write_text(B + "\n")
    assert read_head(tmp_path) == B
    (refs / "topic").unlink()
    (git / "packed-refs").write_text("# pack-refs\n" + A + " refs/heads/topic\n")
    assert read_head(tmp_path) == A


def test_worktree_common_and_backlink(tmp_path, monkeypatch):
    for key in ("GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE", "GIT_NAMESPACE"):
        monkeypatch.delenv(key, raising=False)
    common = tmp_path / "main/.git"
    gitdir = common / "worktrees/topic"
    gitdir.mkdir(parents=True)
    root = tmp_path / "checkout"
    root.mkdir()
    (root / ".git").write_text(f"gitdir: {gitdir}\n")
    (gitdir / "commondir").write_text("../..\n")
    (gitdir / "gitdir").write_text(str(root / ".git") + "\n")
    (gitdir / "HEAD").write_text("ref: refs/heads/topic\n")
    (common / "packed-refs").write_text(B + " refs/heads/topic\n")
    assert read_head(root) == B
    (gitdir / "gitdir").write_text(str(tmp_path / "other/.git"))
    with pytest.raises(ValueError, match="backlink"):
        read_head(root)


@pytest.mark.parametrize("ref", ["refs/heads/../config", "refs/heads/a.lock", "refs/tags/foo", "refs/heads/a~b"])
def test_unsafe_reference_is_rejected(tmp_path, monkeypatch, ref):
    for key in ("GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE", "GIT_NAMESPACE"):
        monkeypatch.delenv(key, raising=False)
    git = tmp_path / ".git"
    git.mkdir()
    (git / "HEAD").write_text("ref: " + ref)
    with pytest.raises(ValueError, match="reference"):
        read_head(tmp_path)


def test_zero_sha_and_environment_override_are_rejected(tmp_path, monkeypatch):
    with pytest.raises(ValueError, match="nonzero"):
        validate_sha("0" * 40)
    monkeypatch.setenv("GIT_DIR", "/untrusted")
    with pytest.raises(ValueError, match="environment"):
        read_head(tmp_path)


def test_symlinked_reference_is_rejected(tmp_path, monkeypatch):
    for key in ("GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE", "GIT_NAMESPACE"):
        monkeypatch.delenv(key, raising=False)
    git = tmp_path / ".git"
    refs = git / "refs/heads"
    refs.mkdir(parents=True)
    (git / "HEAD").write_text("ref: refs/heads/topic")
    (git / "config").write_text(A)
    try:
        (refs / "topic").symlink_to(git / "config")
    except OSError:
        pytest.skip("symlink creation is unavailable")
    with pytest.raises(ValueError, match="symlink"):
        read_head(tmp_path)


def test_runner_rejects_mismatched_head(monkeypatch):
    from tools import wave10_draw_mutations as runner

    monkeypatch.setattr(runner, "read_head", lambda _root: A)
    with pytest.raises(ValueError, match="differs from checkout HEAD"):
        runner.run(["04"], B)


def test_inventory_rejects_mismatched_head(tmp_path, monkeypatch):
    from tools import wave10_corpus_inventory as inventory

    monkeypatch.setattr(inventory, "read_head", lambda _root: A)
    monkeypatch.setattr(
        "sys.argv",
        [
            "inventory",
            "--source-sha",
            B,
            "--manifest",
            str(tmp_path / "manifest"),
            "--output",
            str(tmp_path / "output"),
            "--metadata",
            str(tmp_path / "metadata"),
        ],
    )
    with pytest.raises(SystemExit) as exc:
        inventory.main()
    assert exc.value.code == 2
    assert not (tmp_path / "output").exists()
