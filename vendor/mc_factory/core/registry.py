"""Asset registry, SHA-256 deduplication scanner, and read-only disk cleanup advisor.
Never deletes user or historical files automatically.
"""
from __future__ import annotations
import shutil
from collections import defaultdict
from pathlib import Path
from typing import Any

from .config import OUTPUTS_ROOT
from .io_util import sha256_file


def disk_summary() -> list[dict[str, Any]]:
    rows = []
    for drive in ("C:\\", "D:\\"):
        p = Path(drive)
        if p.exists():
            u = shutil.disk_usage(p)
            rows.append({
                "drive": drive[0],
                "totalGB": round(u.total / (1024**3), 2),
                "usedGB": round(u.used / (1024**3), 2),
                "freeGB": round(u.free / (1024**3), 2),
            })
    return rows


def scan_assets(target_dirs: list[Path], max_files: int = 2000) -> dict[str, Any]:
    """Builds a content-hash asset index and identifies duplicate files (read-only)."""
    entries: list[dict[str, Any]] = []
    by_hash: dict[str, list[dict[str, Any]]] = defaultdict(list)
    total_bytes = 0
    seen_files = 0
    exts = {".png", ".ogg", ".wav", ".json", ".bbmodel", ".jar", ".pmx", ".obj", ".glb"}

    for root in target_dirs:
        if not root.is_dir():
            continue
        for fp in root.rglob("*"):
            if seen_files >= max_files:
                break
            if not fp.is_file() or fp.suffix.lower() not in exts:
                continue
            # Skip Gradle internal caches and temp worlds
            parts_low = {p.lower() for p in fp.parts}
            if ".cache" in parts_low or "saves" in parts_low or "node_modules" in parts_low:
                continue
            size = fp.stat().st_size
            digest = sha256_file(fp) if size <= 50 * 1024 * 1024 else "SKIP_LARGE"
            rec = {
                "assetId": f"{fp.stem}_{digest[:8]}",
                "path": str(fp.relative_to(OUTPUTS_ROOT)) if str(fp).startswith(str(OUTPUTS_ROOT)) else str(fp),
                "type": fp.suffix.lower().lstrip("."),
                "bytes": size,
                "sha256": digest,
                "license": "local_audit_required",
            }
            entries.append(rec)
            if digest != "SKIP_LARGE" and size > 0:
                by_hash[digest].append(rec)
            total_bytes += size
            seen_files += 1

    duplicates = []
    reclaimable_bytes = 0
    for digest, group in by_hash.items():
        if len(group) > 1:
            waste = group[0]["bytes"] * (len(group) - 1)
            reclaimable_bytes += waste
            duplicates.append({"sha256": digest[:16], "count": len(group), "wasteBytes": waste, "files": [g["path"] for g in group[:5]]})
    duplicates.sort(key=lambda d: d["wasteBytes"], reverse=True)

    # Read-only folder size summary for historical outputs
    folder_sizes = []
    if OUTPUTS_ROOT.is_dir():
        for d in sorted(OUTPUTS_ROOT.iterdir()):
            if not d.is_dir():
                continue
            if d.name.startswith("MC-Campaign-09") or d.name in ("MC-Workshop", "MC-P0", "MC-Factory"):
                sz = sum(f.stat().st_size for f in d.rglob("*") if f.is_file())
                folder_sizes.append({"folder": d.name, "sizeMB": round(sz / (1024**2), 1)})
    folder_sizes.sort(key=lambda x: x["sizeMB"], reverse=True)

    return {
        "scannedFiles": len(entries),
        "totalMB": round(total_bytes / (1024**2), 2),
        "duplicateGroups": len(duplicates),
        "reclaimableMB": round(reclaimable_bytes / (1024**2), 2),
        "topDuplicates": duplicates[:15],
        "folderSizes": folder_sizes[:15],
        "disks": disk_summary(),
        "advice": "READ-ONLY: review duplicate JAR/snapshot backups manually; never delete active caches or history without backup.",
    }
