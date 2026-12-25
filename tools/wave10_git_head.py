"""Read the revision of a standard Git checkout without invoking Git.

Supports detached HEAD, ordinary worktrees, loose branch refs and packed refs.
Only Git metadata files needed for HEAD are read. Unsupported layouts fail closed.
"""

import os
import re
from pathlib import Path

SHA = re.compile(r"[0-9a-f]{40}")


def validate_sha(value):
    if not isinstance(value, str) or not SHA.fullmatch(value) or value == "0" * 40:
        raise ValueError("expected a nonzero full lowercase 40-character Git SHA")
    return value


def _read_file(base, relative, limit=4096):
    path = base
    for part in Path(relative).parts:
        if part in ("", ".", "..") or Path(part).is_absolute():
            raise ValueError("unsafe Git metadata path")
        path = path / part
        if path.is_symlink():
            raise ValueError("symlinked Git metadata is unsupported")
    if not path.is_file():
        raise ValueError("missing Git metadata")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Git metadata exceeds size limit")
    try:
        return data.decode("utf-8").strip()
    except UnicodeDecodeError as exc:
        raise ValueError("invalid Git metadata encoding") from exc


def _git_directory(root):
    dotgit = root / ".git"
    if dotgit.is_symlink():
        raise ValueError("symlinked Git directory is unsupported")
    if dotgit.is_dir():
        if (dotgit / "commondir").exists() or (dotgit / "commondir").is_symlink():
            raise ValueError("unexpected Git common directory")
        return dotgit, dotgit
    pointer = _read_file(root, ".git")
    if not pointer.startswith("gitdir: ") or "\n" in pointer:
        raise ValueError("unsupported Git directory pointer")
    gitdir = (root / pointer.removeprefix("gitdir: ")).resolve()
    common = gitdir.parent.parent
    if gitdir.parent.name != "worktrees" or common.name != ".git":
        raise ValueError("unsupported Git directory layout")
    if _read_file(gitdir, "commondir") != "../..":
        raise ValueError("unsupported Git common directory")
    backlink = _read_file(gitdir, "gitdir")
    if (gitdir / backlink).resolve() != dotgit:
        raise ValueError("Git worktree backlink mismatch")
    return gitdir, common


def _valid_ref(ref):
    return (
        ref.startswith("refs/heads/")
        and not any(part in ("", ".", "..") or part.endswith(".lock") for part in ref.split("/"))
        and not ref.endswith(".")
        and ".." not in ref
        and "@{" not in ref
        and not re.search(r"[\x00-\x20\x7f~^:?*\[\\]", ref)
    )


def read_head(root):
    """Return HEAD for a trusted checkout, or reject an unsupported layout."""
    if any(key in os.environ for key in ("GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE", "GIT_NAMESPACE")):
        raise ValueError("Git environment overrides are unsupported")
    root = Path(root).resolve()
    gitdir, common = _git_directory(root)
    head = _read_file(gitdir, "HEAD")
    if not head.startswith("ref: "):
        return validate_sha(head)
    ref = head.removeprefix("ref: ")
    if not _valid_ref(ref):
        raise ValueError("unsupported HEAD reference")
    loose = common / ref
    if loose.exists() or loose.is_symlink():
        return validate_sha(_read_file(common, ref))
    packed = _read_file(common, "packed-refs", limit=16 * 1024 * 1024)
    matches = []
    for line in packed.splitlines():
        if line.startswith(("#", "^")):
            continue
        fields = line.split(" ")
        if len(fields) == 2 and fields[1] == ref:
            matches.append(validate_sha(fields[0]))
    if len(matches) != 1:
        raise ValueError("HEAD reference missing or ambiguous")
    return matches[0]
