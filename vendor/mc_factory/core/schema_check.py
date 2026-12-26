"""JSON Schema validator + license/authorization release gate + duplicate-ID checker."""
from __future__ import annotations
from pathlib import Path
from typing import Any

import jsonschema

from .config import SCHEMAS_DIR
from .io_util import FactoryError, read_json, require

ALLOWED_LICENSES = {"original", "mit", "cc0", "authorized_local_only"}
PUBLISHABLE_LICENSES = {"original", "mit", "cc0"}


def load_schema(schema_name: str) -> dict[str, Any]:
    path = SCHEMAS_DIR / f"{schema_name}.schema.json"
    require(path.is_file(), f"unknown schema: {schema_name}", category="missing_schema")
    return read_json(path)


def validate_data(data: Any, schema_name: str, source_label: str = "<memory>") -> None:
    schema = load_schema(schema_name)
    try:
        jsonschema.validate(instance=data, schema=schema)
    except jsonschema.ValidationError as exc:
        loc = ".".join(str(p) for p in exc.absolute_path) or "<root>"
        raise FactoryError(
            f"[{schema_name}] {source_label} @ {loc}: {exc.message}",
            category="schema_error",
            hint=f"Check fields against schemas/{schema_name}.schema.json",
        ) from exc


def validate_unique_ids(items: list[dict[str, Any]], key: str = "id", label: str = "items") -> None:
    seen: set[str] = set()
    for idx, item in enumerate(items):
        val = item.get(key)
        require(isinstance(val, str) and bool(val), f"{label}[{idx}] missing '{key}'", category="schema_error")
        require(val not in seen, f"duplicate {key} '{val}' in {label}", category="duplicate_id")
        seen.add(val)


def enforce_license_gate(meta: dict[str, Any], require_publishable: bool = False, label: str = "asset") -> None:
    lic = meta.get("license", {})
    status = lic.get("status", "missing") if isinstance(lic, dict) else "missing"
    source = lic.get("source", "") if isinstance(lic, dict) else ""
    require(isinstance(source, str) and source.strip(),
            f"{label}: missing asset source attribution", category="license_error",
            hint="Fill license.source with origin/author before building.")
    require(status in ALLOWED_LICENSES,
            f"{label}: disallowed or missing license.status={status!r}", category="license_error",
            hint=f"Allowed: {sorted(ALLOWED_LICENSES)}")
    if require_publishable:
        require(status in PUBLISHABLE_LICENSES,
                f"{label}: license.status={status!r} cannot be published externally",
                category="license_release_blocked",
                hint="Replace private/local-only assets with original/MIT/CC0 assets before publishing.")
