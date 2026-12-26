"""Change-impact analyzer: maps modified file paths to affected test levels (L0..L7).
Ensures editing a texture doesn't force full damage tests, while touching weapon grips
forces animation/collision checks and touching network sync forces dual-client L5.
"""
from __future__ import annotations

RULES: list[tuple[tuple[str, ...], list[str], str]] = [
    ((".png", "textures/", "credits/"), ["L0", "L2"], "Visual texture/credit change -> schema + asset checks"),
    (("grip", "weapon", "animation", "retarget", ".bbmodel", ".geo.json"), ["L0", "L1", "L2", "L4"],
     "Rig/weapon/animation change -> retarget, collision, and single-client check"),
    (("balance.json", "skills/", "skill", "damage", "armory", "loadout"), ["L0", "L1", "L2", "L3"],
     "Combat math/skill change -> unit balance regression + build"),
    (("enemy", "boss", "sentinel", "wave", "greenhouse", "finaltrain"), ["L0", "L1", "L2", "L3", "L4"],
     "Enemy/boss logic change -> unit + build + single-client combat"),
    (("quest", "chapter", "sample", "transfer", "codex", "dialogue"), ["L0", "L1", "L2", "L3", "L4"],
     "Chapter/quest change -> graph check + unit + build + single-client"),
    (("coop", "rejoin", "network", "sync", "station.java", "returnrail", "escort", "panelsnapshots"),
     ["L0", "L1", "L2", "L3", "L4", "L5"],
     "Network/multiplayer/server-boundary change -> full L0-L5 incl. dual-client"),
    (("renderer", "oldfx", "particle", "vfx", "effects/"), ["L0", "L2", "L3", "L4", "L6"],
     "Rendering/VFX change -> visual budget + frame-time benchmark"),
]


def infer_levels(changed_paths: list[str]) -> dict[str, object]:
    levels: set[str] = {"L0"}
    reasons: list[str] = []
    for raw in changed_paths:
        low = raw.replace("\\", "/").lower()
        matched = False
        for tokens, lvls, desc in RULES:
            if any(tok in low for tok in tokens):
                levels.update(lvls)
                if desc not in reasons:
                    reasons.append(desc)
                matched = True
        if not matched:
            levels.update(["L0", "L1"])
            r = "Unclassified change -> default L0+L1"
            if r not in reasons:
                reasons.append(r)
    ordered = sorted(levels, key=lambda x: int(x[1:]))
    return {"changedFiles": changed_paths, "levels": ordered, "reasons": reasons}
