"""Batch enemy & boss generator and anomaly detector for MC-Factory.
Supports 8 archetypes (6 enemy + 2 boss) and 17 reusable behavior components.
"""
from __future__ import annotations
from pathlib import Path
from typing import Any

from core.config import WORK_DIR
from core.io_util import log_event, require, valid_id, write_json_atomic
from core.schema_check import validate_data, validate_unique_ids

ARCHETYPES = {
    "melee":           {"label": "普通近战敌人", "baseHp": 180,  "baseAtk": 16, "baseShield": 0},
    "ranged":          {"label": "普通远程敌人", "baseHp": 120,  "baseAtk": 18, "baseShield": 0},
    "heavy":           {"label": "重甲敌人",     "baseHp": 360,  "baseAtk": 24, "baseShield": 120},
    "fast":            {"label": "高速敌人",     "baseHp": 150,  "baseAtk": 20, "baseShield": 0},
    "flying":          {"label": "飞行敌人",     "baseHp": 165,  "baseAtk": 19, "baseShield": 40},
    "elite":           {"label": "精英敌人",     "baseHp": 520,  "baseAtk": 30, "baseShield": 200},
    "boss_2phase":     {"label": "双阶段首领",   "baseHp": 1800, "baseAtk": 38, "baseShield": 420},
    "boss_multiphase": {"label": "多阶段首领",   "baseHp": 2800, "baseAtk": 44, "baseShield": 600},
}


def validate_enemy(spec: dict[str, Any]) -> dict[str, Any]:
    validate_data(spec, "enemy", source_label=spec.get("id", "<enemy>"))
    valid_id(spec["id"], "enemy.id")
    anomalies: list[str] = []

    aggro = float(spec.get("aggroRange", 14.0))
    leash = float(spec.get("leashRange", 28.0))
    if leash <= aggro:
        anomalies.append(f"leashRange ({leash}) <= aggroRange ({aggro}): target loss/reset thrashing")

    drop_keys = [d["dedupKey"] for d in spec["drops"]]
    if len(drop_keys) != len(set(drop_keys)):
        anomalies.append("duplicate drop dedupKey: double-loot risk")

    for atk in spec["attacks"]:
        if atk["hitTick"] < atk["telegraphTicks"]:
            anomalies.append(f"attack '{atk['id']}': hitTick ({atk['hitTick']}) < telegraphTicks ({atk['telegraphTicks']})")
        if atk["hitTick"] >= atk["durationTicks"]:
            anomalies.append(f"attack '{atk['id']}': hitTick ({atk['hitTick']}) >= durationTicks ({atk['durationTicks']})")
        if atk["range"] > spec["reach"] * 1.25 and spec["archetype"] != "ranged":
            anomalies.append(f"attack '{atk['id']}': range ({atk['range']}) exceeds body reach ({spec['reach']})")

    if "multiplayer_switch" in spec["behaviors"] and not spec.get("multiplayerTargetSwitch", False):
        anomalies.append("behavior includes multiplayer_switch but multiplayerTargetSwitch=false")

    return {
        "id": spec["id"],
        "kind": "enemy",
        "archetype": spec["archetype"],
        "stateMachine": ["idle", "alert", "chase", "telegraph", "attack", "recover", "leash_reset", "dead"],
        "anomalies": anomalies,
        "passed": len(anomalies) == 0,
    }


def validate_boss(spec: dict[str, Any]) -> dict[str, Any]:
    validate_data(spec, "boss", source_label=spec.get("id", "<boss>"))
    valid_id(spec["id"], "boss.id")
    anomalies: list[str] = []

    # Phases must have strictly descending HP thresholds and unique phase numbers
    phases = spec["phases"]
    nums = [p["phase"] for p in phases]
    if nums != sorted(nums) or len(nums) != len(set(nums)):
        anomalies.append(f"phase numbers not strictly ascending/unique: {nums}")
    thresholds = [p["hpThreshold"] for p in phases]
    if any(a <= b for a, b in zip(thresholds, thresholds[1:])):
        anomalies.append(f"phase hpThresholds must strictly descend: {thresholds}")

    for p in phases:
        if len(p["summonIds"]) > spec["summonLimit"]:
            anomalies.append(f"phase {p['phase']}: summonIds count exceeds summonLimit ({spec['summonLimit']})")
        for atk in p["attacks"]:
            if atk["hitTick"] < atk["telegraphTicks"]:
                anomalies.append(f"phase {p['phase']} attack '{atk['id']}': hitTick < telegraphTicks")
            if atk["hitTick"] >= atk["durationTicks"]:
                anomalies.append(f"phase {p['phase']} attack '{atk['id']}': hitTick >= durationTicks")

    drop_keys = [d["dedupKey"] for d in spec["drops"]]
    if len(drop_keys) != len(set(drop_keys)):
        anomalies.append("duplicate boss drop dedupKey")

    return {
        "id": spec["id"],
        "kind": "boss",
        "archetype": spec["archetype"],
        "phases": len(phases),
        "stateMachine": ["idle", "engage", "telegraph", "attack", "phase_transition", "shield_break", "enrage", "dead_cleanup"],
        "anomalies": anomalies,
        "passed": len(anomalies) == 0,
    }


def batch_generate_roster(specs: list[dict[str, Any]], out_dir: Path | None = None) -> dict[str, Any]:
    """Validates and emits a batch of enemies and bosses with duplicate-ID rejection."""
    validate_unique_ids(specs, key="id", label="enemy_boss_batch")
    results = []
    for sp in specs:
        res = validate_boss(sp) if "phases" in sp else validate_enemy(sp)
        results.append(res)
    dest = (out_dir or (WORK_DIR / "enemies")).resolve()
    dest.mkdir(parents=True, exist_ok=True)
    report = {
        "total": len(results),
        "passed": sum(1 for r in results if r["passed"]),
        "failed": sum(1 for r in results if not r["passed"]),
        "items": results,
    }
    write_json_atomic(dest / "roster_report.json", report)
    log_event("enemy_batch_validated", {"total": report["total"], "failed": report["failed"]})
    return report
