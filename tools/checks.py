"""Automatic checks on model answers, reusing MC-Factory's own validators (schemas + game rules).

A ticket opts in by starting its summary with a tag such as `[check:enemy]`.
The check never edits the answer. It only says pass or fail and lists the problems,
so a human can retry the ticket; the next attempt sees the problem list (see wave_runner.compose).
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

MC_FACTORY = Path(__file__).resolve().parents[1] / "vendor" / "mc_factory"
sys.path.insert(0, str(Path(__file__).resolve().parent))
import scale as sc  # noqa: E402
TAG_RE = re.compile(r"^\[check:(enemy|boss|chapter|vfx|character|weapon|skill|animation)\]")
FENCE_RE = re.compile(r"```(?:json)?\s*\n(.*?)```", re.S)
MAX_ERRORS = 20
SCHEMA_CHECKS = {
    "character": "character",
    "weapon": "weapon",
    "skill": "skill",
    "animation": "animation_report",
}
ID_CHECK_KINDS = {"enemy", "boss", "chapter", "vfx", "character", "weapon", "skill"}


def tag_of(summary: str) -> str | None:
    m = TAG_RE.match(summary or "")
    return m.group(1) if m else None


def _factory():
    if str(MC_FACTORY) not in sys.path:
        sys.path.insert(0, str(MC_FACTORY))
    from core.io_util import FactoryError
    from core.schema_check import validate_data
    from effects.presets import compile_vfx
    from enemies.generator import validate_boss, validate_enemy
    from quests.generator import analyze_chapter
    return FactoryError, validate_data, validate_enemy, validate_boss, analyze_chapter, compile_vfx


def extract_json(text: str):
    """First ```json fence, else the first JSON value in the text."""
    for block in FENCE_RE.findall(text):
        try:
            return json.loads(block)
        except json.JSONDecodeError:
            continue
    dec = json.JSONDecoder()
    for i, ch in enumerate(text):
        if ch in "[{":
            try:
                return dec.raw_decode(text, i)[0]
            except json.JSONDecodeError:
                continue
    raise ValueError("no JSON found in the answer")


def ids_from(kind: str, text: str) -> list[str]:
    """Ids declared by an accepted upstream answer, for cross-reference checks. Bad JSON gives []."""
    try:
        data = extract_json(text)
    except ValueError:
        return []
    items = data if isinstance(data, list) else [data]
    return [x["id"] for x in items if isinstance(x, dict) and isinstance(x.get("id"), str)]


def _as_list(data, kind):
    if isinstance(data, dict):
        return [data]
    if isinstance(data, list) and data and all(isinstance(x, dict) for x in data):
        return data
    raise ValueError(f"{kind}: expected an object or a non-empty list of objects")


_DEFAULT_SCALE: dict | None = None


class ScaleUnavailable(Exception):
    pass


def default_scale() -> dict:
    """Game ranges from the default balance.json, cached only on success.

    Raises ScaleUnavailable when that file is missing or broken: never fall back to "no range check".
    """
    global _DEFAULT_SCALE
    if _DEFAULT_SCALE is None:
        try:
            got = sc.derive()
        except (OSError, ValueError, KeyError, TypeError) as ex:
            raise ScaleUnavailable(f"default game ranges unavailable ({sc.DEFAULT_BALANCE}): "
                                   f"{type(ex).__name__}: {ex}; pass scale=... or scale={{}} to skip") from ex
        if not got:
            raise ScaleUnavailable(f"default game ranges are empty ({sc.DEFAULT_BALANCE})")
        _DEFAULT_SCALE = got
    return _DEFAULT_SCALE


def run_check(kind: str, text: str, known: dict[str, list[str]] | None = None, scale: dict | None = None) -> dict:
    """Return {ok, kind, items, errors, details}. Never raises for bad answers; raises only for unknown kind.

    scale=None checks numbers against the default game ranges; pass scale={} to skip the range check.
    """
    FactoryError, validate_data, validate_enemy, validate_boss, analyze_chapter, compile_vfx = _factory()
    known = known or {}
    if scale is None and kind in ("enemy", "boss"):  # only these have number ranges
        try:
            scale = default_scale()
        except ScaleUnavailable as ex:  # cannot judge the numbers: fail closed, say why
            return {"ok": False, "kind": kind, "items": 0, "errors": [str(ex)], "error_count": 1,
                    "details": [], "range_checked": False}
    errors: list[str] = []
    details: list = []
    items: list = []
    try:
        items = _as_list(extract_json(text), kind)
    except ValueError as ex:
        return {"ok": False, "kind": kind, "items": 0, "errors": [str(ex)], "details": []}
    if kind in ID_CHECK_KINDS:
        bad = [x.get("id") for x in items if not isinstance(x.get("id"), str)]
        if bad:
            errors.append(f"id must be a string, got {[type(b).__name__ for b in bad]}")
        ids = [x["id"] if isinstance(x.get("id"), str) else None for x in items]
    else:
        ids = []
    dup = sorted({i for i in ids if ids.count(i) > 1 and i is not None})
    if dup:
        errors.append(f"duplicate ids: {dup}")
    clash = sorted(set(ids) & set(known.get("enemy", []) + known.get("boss", [])) - {None})
    if kind in ("enemy", "boss") and clash:
        errors.append(f"ids already used upstream: {clash}")
    for x in items:
        if kind == "animation":
            label = x.get("targetCharacter") or "animation_report"
        else:
            label = x["id"] if isinstance(x.get("id"), str) else "?"
        try:
            if kind == "enemy":
                r = validate_enemy(x)
                atk = [a["id"] for a in x["attacks"]]
                if len(atk) != len(set(atk)):
                    r["anomalies"].append("duplicate attack id")
                errors += [f"{label}: {a}" for a in r["anomalies"]]
                tier = "elite" if x.get("archetype") == "elite" else "normal"
                errors += [f"{label}: {v}" for v in sc.violations(x, tier, scale or {})]
            elif kind == "boss":
                r = validate_boss(x)
                errors += [f"{label}: {a}" for a in r["anomalies"]]
                errors += [f"{label}: {v}" for v in sc.violations(x, "boss", scale or {})]
                if known.get("enemy"):
                    for p in x["phases"]:
                        miss = sorted(set(p["summonIds"]) - set(known["enemy"]))
                        if miss:
                            errors.append(f"{label}: phase {p['phase']} summons unknown enemies {miss}")
            elif kind == "chapter":
                r = analyze_chapter(x)
                errors += [f"{label}: {i['kind']} {i['detail']}" for i in r["issues"] if i["severity"] == "error"]
                pool = set(known.get("enemy", []) + known.get("boss", []))
                if pool:
                    for n in x["nodes"]:
                        miss = sorted(set(n.get("enemyIds", [])) - pool)
                        if miss:
                            errors.append(f"{label}: node {n['id']} uses unknown enemies {miss}")
            elif kind == "vfx":
                r = compile_vfx(x)
            elif kind in SCHEMA_CHECKS:
                schema_name = SCHEMA_CHECKS[kind]
                validate_data(x, schema_name, label)
                r = {"schema": schema_name, "id": x.get("id", label)}
            else:
                raise KeyError(kind)
            details.append(r)
        except FactoryError as ex:
            errors.append(f"{label}: {ex}")
        except (KeyError, TypeError, AttributeError, ValueError) as ex:
            if isinstance(ex, KeyError) and ex.args == (kind,):
                raise
            errors.append(f"{label}: malformed ({type(ex).__name__}: {ex})")
    return {"ok": not errors, "kind": kind, "items": len(items), "errors": errors[:MAX_ERRORS],
            "error_count": len(errors), "details": details}
