"""Atomic JSON/text IO, strict duplicate-key/nonfinite parsing, hashing, and logging."""
from __future__ import annotations
import hashlib
import json
import os
import re
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import LOGS_DIR

SAFE_ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,47}$")
RESERVED_WIN = re.compile(r"^(con|prn|aux|nul|com[0-9]|lpt[0-9])$")


class FactoryError(ValueError):
    """Structured error carrying machine-readable category & remediation hint."""
    def __init__(self, message: str, category: str = "validation", hint: str = "") -> None:
        super().__init__(message)
        self.category = category
        self.hint = hint


def require(cond: bool, message: str, category: str = "validation", hint: str = "") -> None:
    if not cond:
        raise FactoryError(message, category=category, hint=hint)


def valid_id(value: Any, label: str = "id") -> str:
    require(isinstance(value, str) and bool(SAFE_ID_RE.match(value)) and not RESERVED_WIN.match(value),
            f"invalid {label}: {value!r} (expected lowercase [a-z][a-z0-9_]{{1,47}})",
            hint="Use lowercase ASCII letters, digits, and underscores only.")
    return value


def read_json(path: Path) -> Any:
    path = Path(path)
    require(path.is_file(), f"missing JSON file: {path}", category="missing_file")
    def no_dup(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k, v in pairs:
            require(k not in out, f"duplicate JSON key '{k}' in {path.name}", category="duplicate_key")
            out[k] = v
        return out
    def no_nan(tok: str) -> Any:
        raise FactoryError(f"non-finite JSON constant '{tok}' in {path.name}", category="non_finite")
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=no_dup, parse_constant=no_nan)
    except json.JSONDecodeError as exc:
        raise FactoryError(f"invalid JSON in {path.name}: {exc}", category="parse_error") from exc


def write_json_atomic(path: Path, data: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp-", suffix=".json", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(raw)
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_obj(obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def log_event(event: str, payload: dict[str, Any]) -> None:
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    day = datetime.now().astimezone().strftime("%Y-%m-%d")
    entry = {
        "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
        "event": event,
        **payload,
    }
    with (LOGS_DIR / f"factory-{day}.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False, allow_nan=False) + "\n")
