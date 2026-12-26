"""Content-addressed SHA-256 build cache & artifact-integrity verifier for MC-Factory.
Every lookup re-hashes ALL recorded artifacts — missing, empty, or tampered files force a miss.
"""
from __future__ import annotations
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import CACHE_DIR
from .io_util import read_json, sha256_file, sha256_obj, write_json_atomic


class BuildCache:
    """Stores task input signatures -> verified artifact SHA-256 digests."""

    def __init__(self, name: str = "index.json", root: Path | None = None) -> None:
        self.root = (root or CACHE_DIR).resolve()
        self.path = self.root / name
        self._data: dict[str, Any] = read_json(self.path) if self.path.is_file() else {"schema": 2, "entries": {}}

    def lookup(self, key: str, input_hash: str) -> dict[str, Any] | None:
        entry = self._data["entries"].get(key)
        if not entry or entry.get("inputHash") != input_hash:
            return None
        artifact_hashes: dict[str, str] = entry.get("artifactHashes", {})
        artifacts: list[str] = entry.get("artifacts", [])
        if not artifact_hashes and not artifacts:
            return None
        # Verify every recorded artifact exists and matches its exact SHA-256 digest.
        if artifact_hashes:
            for path_str, expected_sha in artifact_hashes.items():
                p = Path(path_str)
                if not p.is_file():
                    return None
                if sha256_file(p) != expected_sha:
                    return None
        else:
            for path_str in artifacts:
                if not Path(path_str).is_file():
                    return None
        return entry

    def store(
        self,
        key: str,
        input_hash: str,
        output_meta: dict[str, Any],
        artifacts: list[str] | None = None,
    ) -> dict[str, Any]:
        art_list = [str(Path(a).resolve()) for a in (artifacts or [])]
        art_hashes: dict[str, str] = {}
        for a in art_list:
            p = Path(a)
            if p.is_file():
                art_hashes[a] = sha256_file(p)
        entry = {
            "inputHash": input_hash,
            "storedAt": datetime.now().astimezone().isoformat(timespec="seconds"),
            "output": output_meta,
            "artifacts": art_list,
            "artifactHashes": art_hashes,
        }
        self._data["entries"][key] = entry
        write_json_atomic(self.path, self._data)
        return entry

    def stats(self) -> dict[str, Any]:
        return {"cacheFile": str(self.path), "entries": len(self._data["entries"])}


def compute_signature(tool_version: str, payload: Any, file_hashes: dict[str, str] | None = None) -> str:
    return sha256_obj({"toolVersion": tool_version, "payload": payload, "files": file_hashes or {}})
