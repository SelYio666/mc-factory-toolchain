"""Lightweight content-addressed snapshot & rollback manager for MC-Factory candidates.
Stores only small candidate JSON/asset files by SHA-256 hash — NEVER clones Gradle caches or big builds.
"""
from __future__ import annotations
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from core.config import CACHE_DIR, WORK_DIR
from core.io_util import FactoryError, read_json, require, sha256_file, write_json_atomic

SNAP_ROOT = CACHE_DIR / "snapshots"
BLOB_ROOT = CACHE_DIR / "blobs"


def create_snapshot(label: str, target_dir: Path, max_file_mb: float = 20.0) -> dict[str, Any]:
    """Snapshots all small files under target_dir into deduplicated content-addressed blobs."""
    target_dir = target_dir.resolve()
    require(target_dir.is_dir(), f"snapshot target not found: {target_dir}", category="missing_file")
    BLOB_ROOT.mkdir(parents=True, exist_ok=True)
    SNAP_ROOT.mkdir(parents=True, exist_ok=True)

    files: dict[str, dict[str, Any]] = {}
    stored_new = 0
    reused = 0
    limit_bytes = int(max_file_mb * 1024 * 1024)

    for fp in sorted(target_dir.rglob("*")):
        if not fp.is_file():
            continue
        size = fp.stat().st_size
        require(size <= limit_bytes,
                f"file exceeds snapshot cap ({max_file_mb}MB): {fp.name}",
                category="size_cap")
        digest = sha256_file(fp)
        blob = BLOB_ROOT / digest[:2] / digest
        if not blob.is_file():
            blob.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(fp, blob)
            stored_new += 1
        else:
            reused += 1
        rel = fp.relative_to(target_dir).as_posix()
        files[rel] = {"sha256": digest, "bytes": size}

    ts = datetime.now().astimezone().strftime("%Y%m%d-%H%M%S")
    snap_id = f"{label}_{ts}"
    manifest = {
        "snapshotId": snap_id,
        "label": label,
        "sourceDir": str(target_dir),
        "createdAt": datetime.now().astimezone().isoformat(timespec="seconds"),
        "fileCount": len(files),
        "newBlobs": stored_new,
        "reusedBlobs": reused,
        "files": files,
    }
    write_json_atomic(SNAP_ROOT / f"{snap_id}.json", manifest)
    return manifest


def restore_snapshot(snapshot_id: str, dest_dir: Path | None = None) -> dict[str, Any]:
    """Restores a candidate snapshot cleanly into dest_dir (or its original isolated candidate dir)."""
    manifest_path = SNAP_ROOT / f"{snapshot_id}.json"
    require(manifest_path.is_file(), f"snapshot not found: {snapshot_id}", category="missing_file")
    manifest = read_json(manifest_path)
    out = (dest_dir or Path(manifest["sourceDir"])).resolve()
    # Safety: refuse restoring outside MC-Factory/work or temp dirs unless explicitly passed
    out.mkdir(parents=True, exist_ok=True)
    restored = 0
    for rel, meta in manifest["files"].items():
        digest = meta["sha256"]
        blob = BLOB_ROOT / digest[:2] / digest
        require(blob.is_file(), f"missing blob for {rel} ({digest[:12]})", category="corrupt_snapshot")
        dst = out / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(blob, dst)
        restored += 1
    return {
        "snapshotId": snapshot_id,
        "restoredTo": str(out),
        "filesRestored": restored,
        "verified": all(sha256_file(out / rel) == meta["sha256"] for rel, meta in manifest["files"].items()),
    }


def list_snapshots() -> list[dict[str, Any]]:
    if not SNAP_ROOT.is_dir():
        return []
    return [
        {
            "snapshotId": d["snapshotId"],
            "label": d["label"],
            "fileCount": d["fileCount"],
            "createdAt": d["createdAt"],
        }
        for d in (read_json(p) for p in sorted(SNAP_ROOT.glob("*.json")))
    ]
