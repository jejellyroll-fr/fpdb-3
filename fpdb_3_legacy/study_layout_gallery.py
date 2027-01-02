"""Gallery packages for layouts referencing the shipped study catalogue."""

from __future__ import annotations

import json
import re
import shutil
import tempfile
from pathlib import Path

from . import stat_packs
from .research_studies import StudyRegistry
from .research_study_layouts import MAX_LAYOUT_BYTES, StudyLayout, decode_layout, encode_layout

PACKAGE_SUFFIX = ".fpdbstudypack"
PACKAGE_VERSION = 1


def _registry(registry: StudyRegistry | None) -> StudyRegistry:
    if registry is not None:
        return registry
    # Gallery validation must see the same shipped studies as Study Explorer,
    # including the mixed-game catalogue.
    from .mixed_game_studies import study_explorer_registry  # noqa: PLC0415

    return study_explorer_registry()


def read_package(data: bytes, *, registry: StudyRegistry | None = None) -> tuple[str, str, StudyLayout]:
    if len(data) > MAX_LAYOUT_BYTES * 2:
        raise ValueError("Study package is too large")
    raw = json.loads(data)
    if (not isinstance(raw, dict) or set(raw) != {"version", "id", "pack_version", "layout"}
            or not isinstance(raw["version"], int) or isinstance(raw["version"], bool)
            or raw["version"] != PACKAGE_VERSION):
        raise ValueError("Unsupported study package version or fields")
    if not isinstance(raw["id"], str) or stat_packs._pack_id_problem(raw["id"]):
        raise ValueError("Invalid study package ID")
    if not isinstance(raw["pack_version"], str) or not stat_packs._MIN_VERSION.fullmatch(raw["pack_version"]):
        raise ValueError("Invalid study package version")
    layout = decode_layout(json.dumps(raw["layout"]), _registry(registry))
    return raw["id"], raw["pack_version"], layout


def package_bytes(layout: StudyLayout, pack_id: str, version: str, *, registry: StudyRegistry | None = None) -> bytes:
    registry = _registry(registry)
    data = json.dumps({"version": PACKAGE_VERSION, "id": pack_id, "pack_version": version,
                       "layout": json.loads(encode_layout(layout, registry))},
                      ensure_ascii=False, indent=2).encode("utf-8") + b"\n"
    read_package(data, registry=registry)
    return data


def package_path(pack_id: str, packs_dir: str | Path | None = None) -> Path:
    if not isinstance(pack_id, str) or stat_packs._pack_id_problem(pack_id):
        raise ValueError("Invalid study package ID")
    root = Path(packs_dir) if packs_dir is not None else stat_packs.user_packs_dir()
    return root / "study-layouts" / (pack_id + PACKAGE_SUFFIX)


def installed_layouts(packs_dir: str | Path | None = None, *,
                      registry: StudyRegistry | None = None) -> tuple[tuple[str, StudyLayout], ...]:
    root = Path(packs_dir) if packs_dir is not None else stat_packs.user_packs_dir()
    if registry is None:
        from .mixed_game_studies import study_explorer_registry  # noqa: PLC0415

        registry = study_explorer_registry(packs_dir=root)
    found = []
    for path in sorted((root / "study-layouts").glob("*" + PACKAGE_SUFFIX)):
        try:
            pack_id, _version, layout = read_package(path.read_bytes(), registry=registry)
            if path == package_path(pack_id, root):
                found.append((pack_id, layout))
        except (ValueError, OSError):
            continue
    return tuple(found)


def write_submission(folder: Path, layout: StudyLayout, *, pack_id: str, version: str,
                     author: str, license_name: str, registry: StudyRegistry | None = None) -> Path:
    """Prepare a gallery contribution using the same index as HUD and stat packs."""
    from . import pack_gallery  # noqa: PLC0415

    data = package_bytes(layout, pack_id, version, registry=registry)
    if not re.fullmatch(r"[a-zA-Z0-9_.-]+", pack_id):
        raise ValueError("Invalid study package ID")
    folder = Path(folder)
    target = folder / pack_id
    if target.exists():
        raise ValueError("The destination already exists")
    folder.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".study-share-", dir=folder))
    try:
        package = staging / "study" / (pack_id + PACKAGE_SUFFIX)
        package.parent.mkdir()
        package.write_bytes(data)
        entry = pack_gallery.index_entry(package, pack_id=pack_id, kind="study", name=layout.name,
                                         version=version, author=author, license=license_name)
        index = {"schema": pack_gallery.INDEX_SCHEMA, "version": pack_gallery.INDEX_VERSION, "packs": [entry]}
        parsed = pack_gallery.parse_index(json.dumps(index))
        if parsed.rejected:
            raise ValueError(str(parsed.rejected))
        (staging / "index-entry.json").write_text(json.dumps(entry, indent=2, ensure_ascii=False) + "\n",
                                                  encoding="utf-8")
        pack_gallery.publish_directory(staging, target)
    finally:
        if staging.exists():
            shutil.rmtree(staging)
    return target
