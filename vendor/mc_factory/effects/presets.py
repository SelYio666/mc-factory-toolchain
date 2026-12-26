"""Reusable VFX preset library (17 presets) with low/mid/high performance budgets.
Preserves attack telegraphs and critical hit feedback even on low quality.
Strictly separated from damage calculation (damageCoupled=false).
"""
from __future__ import annotations
from typing import Any

from core.io_util import require, valid_id
from core.schema_check import validate_data

VFX_PRESETS: dict[str, dict[str, Any]] = {
    "slash_trail":    {"label": "刀光",     "mcParticle": "sweep_attack",   "baseBudget": 10, "decorative": False},
    "sword_wave":     {"label": "剑气",     "mcParticle": "soul_fire_flame","baseBudget": 18, "decorative": False},
    "afterimage":     {"label": "残影",     "mcParticle": "end_rod",        "baseBudget": 12, "decorative": True},
    "flame":          {"label": "火焰",     "mcParticle": "flame",          "baseBudget": 16, "decorative": True},
    "frost":          {"label": "冰霜",     "mcParticle": "snowflake",      "baseBudget": 16, "decorative": True},
    "lightning":      {"label": "雷电",     "mcParticle": "electric_spark", "baseBudget": 20, "decorative": False},
    "energy_ring":    {"label": "能量环",   "mcParticle": "dust",           "baseBudget": 24, "decorative": True},
    "explosion":      {"label": "爆炸",     "mcParticle": "explosion",      "baseBudget": 22, "decorative": False},
    "shockwave":      {"label": "冲击波",   "mcParticle": "sonic_boom",     "baseBudget": 20, "decorative": False},
    "ground_crack":   {"label": "地面裂纹", "mcParticle": "block",          "baseBudget": 14, "decorative": True},
    "shield_break":   {"label": "破盾",     "mcParticle": "crit",           "baseBudget": 18, "decorative": False},
    "hit_flash":      {"label": "命中闪光", "mcParticle": "damage_indicator","baseBudget": 6, "decorative": False},
    "charge_glow":    {"label": "蓄力光效", "mcParticle": "enchant",        "baseBudget": 14, "decorative": False},
    "energy_gather":  {"label": "能量聚集", "mcParticle": "portal",         "baseBudget": 18, "decorative": True},
    "space_warp":     {"label": "空间扭曲", "mcParticle": "reverse_portal", "baseBudget": 24, "decorative": True},
    "enter_fx":       {"label": "角色入场", "mcParticle": "end_rod",        "baseBudget": 16, "decorative": True},
    "exit_fx":        {"label": "角色退场", "mcParticle": "cloud",          "baseBudget": 12, "decorative": True},
}

TIER_MULTIPLIERS = {
    "low":  {"decor": 0.0, "critical": 0.55, "minCritical": 3},
    "mid":  {"decor": 0.55, "critical": 0.85, "minCritical": 4},
    "high": {"decor": 1.0, "critical": 1.0, "minCritical": 6},
}


def compile_vfx(spec: dict[str, Any]) -> dict[str, Any]:
    """Validates a VFX spec and computes concrete low/mid/high particle budgets."""
    validate_data(spec, "vfx", source_label=spec.get("id", "<vfx>"))
    valid_id(spec["id"], "vfx.id")
    require(spec["damageCoupled"] is False, f"vfx {spec['id']}: VFX must never couple to damage math", category="design_rule")
    preset = VFX_PRESETS[spec["preset"]]
    is_critical = bool(spec["telegraphCritical"] or not preset["decorative"])

    budgets: dict[str, dict[str, Any]] = {}
    for tier, mult in TIER_MULTIPLIERS.items():
        if is_critical:
            count = max(mult["minCritical"], int(round(spec["particleCount"] * mult["critical"])))
            enabled = True
        else:
            count = int(round(spec["particleCount"] * mult["decor"]))
            enabled = count > 0
        budgets[tier] = {
            "enabled": enabled,
            "particleCount": count,
            "preserveTelegraph": is_critical,
            "estimatedCostScore": round(count * spec["scale"] * (1.0 + spec["trailLength"] * 0.05), 2),
        }

    return {
        "id": spec["id"],
        "preset": spec["preset"],
        "label": preset["label"],
        "mcParticle": preset["mcParticle"],
        "color": spec["color"],
        "bone": spec["bone"],
        "triggerTick": spec["triggerTick"],
        "durationTicks": spec["durationTicks"],
        "seed": spec["seed"],
        "damageCoupled": False,
        "telegraphCritical": is_critical,
        "budgets": budgets,
    }


def list_presets() -> list[dict[str, Any]]:
    return [{"id": k, **v} for k, v in VFX_PRESETS.items()]
