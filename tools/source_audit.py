"""Inventory external model packages before they enter a Minecraft project.

The audit is intentionally format-light. It records every file in a directory or
ZIP, hashes each file, catches duplicate paths and case-insensitive duplicate
basenames, and uses printable strings in PMX files to find missing image files.
The texture scan is a warning-oriented heuristic because PMX packages can use
multiple encodings and virtual paths.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import zipfile
from pathlib import Path, PurePosixPath

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".tga", ".dds", ".bmp", ".webp"}
_TOKEN_RE = re.compile(r"[A-Za-z0-9_./\\\-%\[\]]{3,}")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _safe_member(name: str) -> str | None:
    value = name.replace("\\", "/")
    path = PurePosixPath(value)
    if not value or path.is_absolute() or ":" in value or any(part in ("", ".", "..") for part in path.parts):
        return None
    return str(path)


def _kind(path: str) -> str:
    lower = path.lower()
    if lower.endswith(".pmx"):
        return "pmx"
    if lower.endswith(".pmd"):
        return "pmd"
    if lower.endswith(".vmd"):
        return "vmd"
    if Path(lower).suffix in IMAGE_EXTENSIONS:
        return "texture"
    return "file"


def _entry(path: str, data: bytes) -> dict:
    return {"path": path, "size": len(data), "sha256": _sha(data), "kind": _kind(path)}


def _inventory_directory(source: Path) -> tuple[list[dict], list[str], str]:
    entries = []
    for path in sorted(p for p in source.rglob("*") if p.is_file() and not p.is_symlink()):
        rel = path.relative_to(source).as_posix()
        safe = _safe_member(rel)
        if safe is None:
            continue
        entries.append(_entry(safe, path.read_bytes()))
    return entries, [], "directory"


def _inventory_zip(source: Path) -> tuple[list[dict], list[str], str]:
    entries = []
    invalid = []
    with zipfile.ZipFile(source) as archive:
        for info in archive.infolist():
            if info.is_dir() or info.filename.endswith(("/", "\\")):
                continue
            safe = _safe_member(info.filename)
            if safe is None:
                invalid.append(info.filename)
                continue
            entries.append(_entry(safe, archive.read(info)))
    return entries, invalid, "zip"


def _duplicate_paths(entries: list[dict], invalid: list[str]) -> list[str]:
    seen = set()
    duplicates = []
    for entry in entries:
        key = entry["path"].casefold()
        if key in seen and entry["path"] not in duplicates:
            duplicates.append(entry["path"])
        seen.add(key)
    return sorted(duplicates)


def _duplicate_names(entries: list[dict]) -> list[dict]:
    groups: dict[str, list[str]] = {}
    for entry in entries:
        name = PurePosixPath(entry["path"]).name
        groups.setdefault(name.casefold(), []).append(entry["path"])
    out = []
    for key, paths in sorted(groups.items()):
        if len(paths) > 1:
            out.append({"name": PurePosixPath(paths[0]).name, "paths": sorted(paths)})
    return out


def _printable_strings(data: bytes) -> list[str]:
    text = data.decode("utf-8", "ignore")
    utf16 = data.decode("utf-16le", "ignore")
    return _TOKEN_RE.findall(text) + _TOKEN_RE.findall(utf16)


def _texture_references(entries: list[dict], data_by_path: dict[str, bytes]) -> list[str]:
    known_paths = {e["path"].casefold() for e in entries}
    known_names = {PurePosixPath(e["path"]).name.casefold() for e in entries}
    refs = set()
    for entry in entries:
        if entry["kind"] != "pmx":
            continue
        for token in _printable_strings(data_by_path.get(entry["path"], b"")):
            cleaned = token.strip().replace("\\", "/")
            if Path(cleaned).suffix.lower() not in IMAGE_EXTENSIONS:
                continue
            cleaned = cleaned.lstrip("./")
            if cleaned.casefold() not in known_paths and PurePosixPath(cleaned).name.casefold() not in known_names:
                refs.add(cleaned)
    return sorted(refs, key=str.casefold)


def audit(source: Path) -> dict:
    source = Path(source).expanduser().resolve()
    if source.is_dir():
        entries, invalid, source_kind = _inventory_directory(source)
        data_by_path = {}
        for entry in entries:
            data_by_path[entry["path"]] = (source / Path(*PurePosixPath(entry["path"]).parts)).read_bytes()
    elif source.is_file() and source.suffix.lower() == ".zip":
        entries = []
        invalid = []
        data_by_path = {}
        with zipfile.ZipFile(source) as archive:
            for info in archive.infolist():
                if info.is_dir() or info.filename.endswith(("/", "\\")):
                    continue
                safe = _safe_member(info.filename)
                if safe is None:
                    invalid.append(info.filename)
                    continue
                data = archive.read(info)
                entries.append(_entry(safe, data))
                data_by_path[safe] = data
        source_kind = "zip"
    else:
        raise ValueError("source must be a directory or a .zip file")

    entries.sort(key=lambda e: e["path"].casefold())
    inventory_bytes = b"".join(
        f"{e['path']}\0{e['size']}\0{e['sha256']}\n".encode("utf-8") for e in entries
    )
    return {
        "source": str(source),
        "source_kind": source_kind,
        "source_sha256": _sha(inventory_bytes),
        "entries": entries,
        "duplicate_paths": _duplicate_paths(entries, invalid),
        "duplicate_names": _duplicate_names(entries),
        "invalid_paths": sorted(invalid),
        "missing_textures": _texture_references(entries, data_by_path),
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="source_audit")
    ap.add_argument("source")
    ap.add_argument("--output")
    ap.add_argument("--strict", action="store_true", help="return 2 when any path, duplicate, or texture issue exists")
    a = ap.parse_args(argv)
    try:
        report = audit(Path(a.source))
        if a.output:
            output = Path(a.output)
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False, indent=2))
        issues = report["invalid_paths"] or report["duplicate_paths"] or report["duplicate_names"] or report["missing_textures"]
        return 2 if a.strict and issues else 0
    except (OSError, ValueError, zipfile.BadZipFile) as ex:
        print(json.dumps({"error": str(ex)}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
