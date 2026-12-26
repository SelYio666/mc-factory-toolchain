"""Build a safe, format-aware manifest for PMX and VMD source packages."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import struct
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

import source_audit

SCHEMA = "mc-factory.model-manifest.v1"


class ManifestError(ValueError):
    """Raised when a model package cannot be read or parsed."""


class _Reader:
    def __init__(self, data: bytes, label: str):
        self.data = data
        self.label = label
        self.offset = 0

    def _read(self, size: int) -> bytes:
        if size < 0 or self.offset + size > len(self.data):
            raise ManifestError(f"truncated {self.label} at offset {self.offset}")
        value = self.data[self.offset:self.offset + size]
        self.offset += size
        return value

    def bytes(self, size: int) -> bytes:
        return self._read(size)

    def unpack(self, fmt: str) -> Any:
        size = struct.calcsize(fmt)
        return struct.unpack("<" + fmt, self._read(size))[0]

    def u8(self) -> int:
        return self.unpack("B")

    def i8(self) -> int:
        return self.unpack("b")

    def u16(self) -> int:
        return self.unpack("H")

    def u32(self) -> int:
        return self.unpack("I")

    def i32(self) -> int:
        return self.unpack("i")

    def f32(self) -> float:
        return self.unpack("f")

    def skip_f32(self, count: int) -> None:
        self._read(4 * count)

    def text(self) -> None:
        length = self.i32()
        if length < 0:
            raise ManifestError(f"negative text length in {self.label}")
        self._read(length)

    def index(self, size: int) -> int:
        if size == 1:
            return self.i8()
        if size == 2:
            return self.unpack("h")
        if size == 4:
            return self.unpack("i")
        raise ManifestError(f"unsupported PMX index size {size} in {self.label}")


def _canonical(data: dict[str, Any]) -> bytes:
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def content_hash(data: dict[str, Any]) -> str:
    value = dict(data)
    value.pop("content_sha256", None)
    return hashlib.sha256(_canonical(value)).hexdigest()


def _skip_vertex(reader: _Reader, bone_size: int, additional_uv: int) -> None:
    reader.skip_f32(3 + 3 + 2 + additional_uv * 4)
    deform = reader.u8()
    if deform == 0:
        reader.index(bone_size)
    elif deform == 1:
        reader.index(bone_size)
        reader.index(bone_size)
        reader.f32()
    elif deform in (2, 4):
        for _ in range(4):
            reader.index(bone_size)
        reader.skip_f32(4)
    elif deform == 3:
        reader.index(bone_size)
        reader.index(bone_size)
        reader.f32()
        reader.skip_f32(3 + 3 + 3)
    else:
        raise ManifestError(f"unsupported PMX vertex deform type {deform} in {reader.label}")
    reader.f32()


def _skip_morph(reader: _Reader, morph_size: int, bone_size: int, rigid_size: int) -> None:
    reader.text()
    reader.text()
    reader.u8()
    morph_type = reader.u8()
    count = reader.u32()
    if morph_type == 0:
        for _ in range(count):
            reader.index(morph_size)
            reader.f32()
    elif morph_type == 1:
        for _ in range(count):
            reader.index(morph_size)
            reader.skip_f32(3)
    elif morph_type == 2:
        for _ in range(count):
            reader.index(bone_size)
            reader.skip_f32(3 + 4)
    elif 3 <= morph_type <= 7:
        for _ in range(count):
            reader.index(morph_size)
            reader.skip_f32(4)
    elif morph_type == 8:
        for _ in range(count):
            reader.index(morph_size)
            reader.u8()
            reader.skip_f32(4 + 3 + 1 + 3 + 4 + 1 + 4 + 4 + 4)
    elif morph_type == 9:
        for _ in range(count):
            reader.index(morph_size)
            reader.f32()
    elif morph_type == 10:
        for _ in range(count):
            reader.index(rigid_size)
            reader.u8()
            reader.skip_f32(3 + 3)
    else:
        raise ManifestError(f"unsupported PMX morph type {morph_type} in {reader.label}")


def _parse_pmx(data: bytes, path: str) -> dict[str, Any]:
    reader = _Reader(data, path)
    if reader.bytes(4) != b"PMX ":
        raise ManifestError(f"invalid PMX signature in {path}")
    reader.f32()
    header_size = reader.u8()
    header = reader.bytes(header_size)
    if len(header) < 8:
        raise ManifestError(f"PMX header is too short in {path}")
    texture_size = header[3]
    bone_size = header[5]
    morph_size = header[6]
    rigid_size = header[7]
    additional_uv = header[1]
    if additional_uv > 4:
        raise ManifestError(f"unsupported PMX additional UV count {additional_uv} in {path}")

    for _ in range(4):
        reader.text()

    vertices = reader.u32()
    for _ in range(vertices):
        _skip_vertex(reader, bone_size, additional_uv)

    materials = reader.u32()
    face_vertices = 0
    for _ in range(materials):
        reader.text()
        reader.text()
        reader.skip_f32(4 + 3 + 1 + 3)
        reader.u8()
        reader.skip_f32(4 + 1)
        reader.index(texture_size)
        reader.index(texture_size)
        reader.u8()
        toon_flag = reader.u8()
        reader.index(1 if toon_flag else texture_size)
        reader.text()
        face_vertices += reader.u32()

    morphs = reader.u32()
    for _ in range(morphs):
        _skip_morph(reader, morph_size, bone_size, rigid_size)

    display_frames = reader.u32()
    for _ in range(display_frames):
        reader.text()
        reader.text()
        reader.u8()
        elements = reader.u32()
        for _ in range(elements):
            target = reader.u8()
            reader.index(bone_size if target == 0 else morph_size)

    bones = reader.u32()
    ik_constraints = 0
    for _ in range(bones):
        reader.text()
        reader.text()
        reader.skip_f32(3)
        reader.index(bone_size)
        reader.i32()
        flags = reader.u16()
        if flags & 0x0001:
            reader.index(bone_size)
        else:
            reader.skip_f32(3)
        if flags & 0x0006:
            reader.index(bone_size)
            reader.f32()
        if flags & 0x0008:
            reader.skip_f32(3)
        if flags & 0x0010:
            reader.skip_f32(6)
        if flags & 0x0020:
            reader.u32()
        if flags & 0x0100:
            ik_constraints += 1
            reader.index(bone_size)
            reader.u32()
            reader.f32()
            links = reader.u32()
            for _ in range(links):
                reader.index(bone_size)
                has_limit = reader.u8()
                if has_limit:
                    reader.skip_f32(6)

    rigid_bodies = reader.u32()
    for _ in range(rigid_bodies):
        reader.text()
        reader.text()
        reader.index(bone_size)
        reader.u8()
        reader.u8()
        reader.u8()
        reader.skip_f32(3 + 3 + 3 + 5)
        reader.u8()

    joints = reader.u32()
    for _ in range(joints):
        reader.text()
        reader.text()
        reader.u8()
        reader.index(rigid_size)
        reader.index(rigid_size)
        reader.skip_f32(3 + 3 + 3 + 3 + 3 + 3 + 3 + 3)

    return {
        "format": "pmx",
        "vertices": vertices,
        "triangles": face_vertices // 3,
        "materials": materials,
        "morphs": morphs,
        "bones": bones,
        "ik_constraints": ik_constraints,
        "rigid_bodies": rigid_bodies,
        "joints": joints,
    }


def _decode_vmd_name(data: bytes) -> str:
    return data.split(b"\0", 1)[0].decode("cp932", errors="replace").strip()


def _parse_vmd(data: bytes, path: str) -> dict[str, Any]:
    reader = _Reader(data, path)
    header = reader.bytes(30)
    if not header.startswith(b"Vocaloid Motion Data"):
        raise ManifestError(f"invalid VMD signature in {path}")
    motions = reader.u32()
    tracks: dict[str, int] = {}
    first_frame: int | None = None
    last_frame: int | None = None
    for _ in range(motions):
        name = _decode_vmd_name(reader.bytes(15)) or "<unnamed>"
        frame = reader.u32()
        reader.skip_f32(3 + 4)
        reader.bytes(64)
        tracks[name] = tracks.get(name, 0) + 1
        first_frame = frame if first_frame is None else min(first_frame, frame)
        last_frame = frame if last_frame is None else max(last_frame, frame)
    return {
        "format": "vmd",
        "motion_records": motions,
        "animation_tracks": len(tracks),
        "frame_start": first_frame,
        "frame_end": last_frame,
        "tracks": [
            {"name": name, "keyframes": count}
            for name, count in sorted(tracks.items(), key=lambda item: item[0].casefold())
        ],
    }


def _read_source_files(source: Path, audit: dict[str, Any]) -> dict[str, bytes]:
    if source.is_dir():
        files = {}
        for entry in audit["entries"]:
            path = PurePosixPath(entry["path"])
            files[entry["path"]] = (source / Path(*path.parts)).read_bytes()
        return files
    files = {}
    with zipfile.ZipFile(source) as archive:
        for info in archive.infolist():
            if info.is_dir() or info.filename.endswith(("/", "\\")):
                continue
            safe = source_audit._safe_member(info.filename)
            if safe is not None and safe not in files:
                files[safe] = archive.read(info)
    return files


def _empty_totals() -> dict[str, int]:
    return {
        "model_files": 0,
        "motion_files": 0,
        "vertices": 0,
        "triangles": 0,
        "materials": 0,
        "morphs": 0,
        "bones": 0,
        "ik_constraints": 0,
        "rigid_bodies": 0,
        "joints": 0,
        "motion_records": 0,
        "animation_tracks": 0,
    }


def build_manifest(source: str | Path) -> dict[str, Any]:
    source_path = Path(source).expanduser().resolve()
    audit = source_audit.audit(source_path)
    data_by_path = _read_source_files(source_path, audit)
    files = []
    totals = _empty_totals()
    warnings = []
    model_kinds = {"pmx", "pmd", "vmd"}

    for entry in audit["entries"]:
        if entry["kind"] not in model_kinds:
            continue
        record: dict[str, Any] = {
            "path": entry["path"],
            "kind": entry["kind"],
            "size": entry["size"],
            "sha256": entry["sha256"],
        }
        if entry["kind"] == "pmd":
            record["parse_status"] = "unsupported"
            record["message"] = "PMD parsing is not implemented by this bridge"
            warnings.append(f"unsupported PMD file: {entry['path']}")
            files.append(record)
            continue
        try:
            stats = _parse_pmx(data_by_path[entry["path"]], entry["path"]) if entry["kind"] == "pmx" else _parse_vmd(data_by_path[entry["path"]], entry["path"])
        except (KeyError, ManifestError) as ex:
            record["parse_status"] = "error"
            record["message"] = str(ex)
            warnings.append(str(ex))
        else:
            record["parse_status"] = "ok"
            record["stats"] = stats
            totals["model_files"] += int(entry["kind"] == "pmx")
            totals["motion_files"] += int(entry["kind"] == "vmd")
            for key in totals:
                if key in stats:
                    totals[key] += int(stats[key])
        files.append(record)

    for issue_key in ("invalid_paths", "duplicate_paths", "duplicate_names", "missing_textures"):
        if audit[issue_key]:
            warnings.append(f"source audit issue: {issue_key}")

    manifest: dict[str, Any] = {
        "schema": SCHEMA,
        "generated_at": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(),
        "source": audit["source"],
        "source_kind": audit["source_kind"],
        "source_sha256": audit["source_sha256"],
        "audit": {
            "invalid_paths": audit["invalid_paths"],
            "duplicate_paths": audit["duplicate_paths"],
            "duplicate_names": audit["duplicate_names"],
            "missing_textures": audit["missing_textures"],
        },
        "files": files,
        "totals": totals,
        "warnings": sorted(set(warnings), key=str.casefold),
    }
    manifest["content_sha256"] = content_hash(manifest)
    return manifest


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="model_manifest")
    parser.add_argument("source", help="PMX/VMD source directory or ZIP")
    parser.add_argument("--output", required=True, help="output model_manifest.json path")
    parser.add_argument("--strict", action="store_true", help="return 2 for audit issues or parse failures")
    args = parser.parse_args(argv)
    try:
        manifest = build_manifest(args.source)
        output = Path(args.output).expanduser().resolve()
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({"manifest": str(output), "files": len(manifest["files"]), "warnings": len(manifest["warnings"])}, ensure_ascii=False))
        parse_errors = any(item.get("parse_status") != "ok" for item in manifest["files"])
        audit_issues = any(manifest["audit"].values())
        return 2 if args.strict and (parse_errors or audit_issues) else 0
    except (OSError, ValueError, zipfile.BadZipFile, ManifestError) as ex:
        print(json.dumps({"error": str(ex)}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())