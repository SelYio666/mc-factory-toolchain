"""P1-01..P1-04 batch templates: enemies, boss, chapter, VFX as one DAG that wave_runner can run.

Each draft ticket starts with a [check:kind] tag, so its answer is checked automatically against
MC-Factory's schema and game rules when it is collected. Every draft still needs a human accept.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import scale as sc  # noqa: E402
import toolchain_plan as tp  # noqa: E402

ONLY_JSON = "只输出一个 json 代码块，不要其他文字，不要使用工具。"

ENEMY = ("[check:enemy]{scale_tag} 为主题「{theme}」设计 {n} 个 Minecraft 1.21.1 普通敌人，用于动作 RPG。" + ONLY_JSON +
         "内容是数组，每个元素字段：id(小写英文+下划线，2-48字)、displayName(中文)、"
         "archetype(melee/ranged/heavy/fast/flying/elite 之一，至少用到 4 种)、hp(≥1)、atk、def、"
         "speed(0.05-1)、shield、reach(0.5-24)、aggroRange、leashRange(必须大于 aggroRange)、"
         "telegraphTicks(4-80)、multiplayerTargetSwitch(布尔)、behaviors(从 patrol alert chase ranged_attack "
         "melee_attack strafe retreat charge leap_attack aoe_attack shield shield_break summon enrage leash_reset "
         "multiplayer_switch 中选；含 multiplayer_switch 时 multiplayerTargetSwitch 必须为 true)、"
         "attacks(数组，每个含 id、range、telegraphTicks、hitTick、durationTicks、damageMul(0.1-10)、"
         "cooldownTicks；hitTick≥telegraphTicks 且 hitTick<durationTicks；非 ranged 的 range 不超过 reach 的 1.25 倍；"
         "同一敌人招式 id 不重复)、drops(数组，每个含 item、count(1-64)、chance(0-1)、dedupKey，dedupKey 不重复)。"
         "时间按 20 刻/秒。{scale_hint}")

BOSS = ("[check:boss]{scale_tag} 为主题「{theme}」设计 1 个首领，召唤物只能用上游已验收敌人的 id。{scale_hint}" + ONLY_JSON +
        "内容是一个对象：id、displayName、archetype(boss_2phase 或 boss_multiphase)、hp(≥100)、atk(≥1)、def、"
        "shield、summonLimit(0-12)、enrageSeconds(30-1200)、phases(至少 2 个，phase 从 1 递增，hpThreshold 严格递减，"
        "triggerOnce 为 true，每阶段 attacks 字段同敌人但 telegraphTicks 6-100、range≤32、damageMul≤15，"
        "summonIds 数量不超过 summonLimit，可选 shieldRegen)、multiplayer(hpScalePerExtraPlayer 0-2，"
        "shieldBreakAtomic、dedupPhaseTransition、dedupSummons、dedupDamagePerTick、cleanupSummonsOnDeath 全为 true)、"
        "drops(同敌人，dedupKey 不重复)。")

CHAPTER = ("[check:chapter] 为主题「{theme}」写一个可玩章节流程，敌人只能用上游已验收的敌人和首领 id。" + ONLY_JSON +
           "内容是一个对象：id、title、template(investigate escort defend chase extract puzzle multi_route "
           "boss_challenge timed 之一)、startNode、replayable、multiplayer(sharedProgress、perPlayerRewards、"
           "rejoinSafe，sharedProgress 为 true 时 rejoinSafe 必须为 true)、checkpoints(节点 id 数组)、"
           "keyItems(可选，每个含 id、recoverable 必须为 true)、nodes(每个含 id、kind(start dialogue choice interact "
           "collect area wave boss checkpoint branch_merge complete)、title、next(后继 id 数组)，可选 requires、npc、"
           "rewardId、keyItem、coords[x,y,z]、enemyIds、terminal)、rewards(每个含 id、claimKey 不重复、items 非空)。"
           "要求：所有节点能从 startNode 走到，没有死路和环，至少一个 complete 节点，最后有一个 boss 节点。"
           "rewards 的 items 只能是物品 id 字符串数组（如 \"minecraft:diamond\"），不写数量；不要加上面没列出的字段。")

VFX = ("[check:vfx] 为主题「{theme}」设计 {n} 个技能特效参数。" + ONLY_JSON +
       "内容是数组，每个元素字段：id、preset(slash_trail sword_wave afterimage flame frost lightning energy_ring "
       "explosion shockwave ground_crack shield_break hit_flash charge_glow energy_gather space_warp enter_fx exit_fx "
       "之一)、color(#RRGGBB)、scale(0.1-10)、speed(0-5)、durationTicks(1-200)、particleCount(1-256)、"
       "alpha(0.05-1)、trailLength(0-20)、bone(挂点骨骼名，如 weapon_tip right_hand root)、triggerTick(0-600)、"
       "seed(非负整数)、qualityTier(low/mid/high)、telegraphCritical(布尔，敌人预警用 true)、damageCoupled(必须 false)，"
       "可选 direction[x,y,z]。特效只管视觉，不能影响伤害。"
       "节奏：triggerTick 不超过 40，durationTicks 预警类 10-30、其余 4-20；预警结束到出手不留空档。"
       "{palette}"
       "空间：预警特效和它对应的出手特效挂在同一个 bone，预警的 scale 不小于出手的 scale（预警圈要盖住真实危险范围）；"
       "敌人预警用 telegraphCritical=true 且 alpha≥0.8，其余为 false；预警放在 low 档（低画质也要看清），主爆发放 mid，纯装饰放 high；"
       "粒子数预警类 24-96，其余不超过 128。")

SIGNOFF = "真人签收「{theme}」内容包：看敌人、首领、章节和特效的自动检查报告，进隔离训练场试玩，确认手感和数值。"


def _check_id(s: str) -> str:
    if not isinstance(s, str) or not re.fullmatch(r"[a-z][a-z0-9_]{1,30}", s):
        raise tp.PlanError("batch id: lowercase letters, digits, underscore; 2-31 chars")
    return s


PALETTE = {
    "frost": "配色：主色用冰原的青、蓝，彼此色相至少差 30 度；预警用一个和主色明显不同的强调色（如品红）。雪地背景很亮，不用近白色。",
    "fire": "配色：主色用熔岩的红、橙、金，彼此色相至少差 25 度；预警用一个冷色强调色（如青白或亮青），在红色地面上一眼可见。不要用霓虹绿、紫这类和火无关的颜色。",
    "volt": "配色：主色用雷电的紫、电蓝，彼此色相至少差 30 度；预警用亮黄强调色。",
    "neutral": "配色：颜色贴合主题，彼此色相至少差 30 度，预警用和场景背景对比最强的颜色。",
}


def content_pack(batch: str, theme: str, enemies: int = 6, vfx: int = 8, routes: dict | None = None,
                 scale: dict | None = None, element: str = "neutral") -> list[dict]:
    """enemy + vfx in parallel -> boss -> chapter -> human signoff. scale: from scale.derive(), or None to skip."""
    b = _check_id(batch)
    if not isinstance(theme, str) or not theme.strip() or len(theme) > 40:
        raise tp.PlanError("theme must be 1-40 chars")
    if not (1 <= enemies <= 12 and 1 <= vfx <= 16):
        raise tp.PlanError("enemies 1-12, vfx 1-16 per batch")
    r = {"enemy": "dsh_codearts", "vfx": "dsh_codearts", "boss": "kiro", "chapter": "kiro", **(routes or {})}
    for k, v in r.items():
        if v not in tp.EXTERNAL_ROUTES:
            raise tp.PlanError(f"{k} must go to an external model route")
    def sc_args(tiers):
        if not scale:
            return {"scale_tag": "", "scale_hint": ""}
        return {"scale_tag": sc.tag(scale, tiers), "scale_hint": sc.hint(scale, tiers)}

    plan = [
        {"id": f"{b}.enemy", "deps": [], "route": r["enemy"],
         "summary": ENEMY.format(theme=theme, n=enemies, **sc_args(["normal", "elite"]))},
        {"id": f"{b}.vfx", "deps": [], "route": r["vfx"], "summary": VFX.format(theme=theme, n=vfx, palette=PALETTE.get(element, PALETTE["neutral"]))},
        {"id": f"{b}.boss", "deps": [f"{b}.enemy"], "route": r["boss"], "summary": BOSS.format(theme=theme, **sc_args(["boss"]))},
        {"id": f"{b}.chapter", "deps": [f"{b}.enemy", f"{b}.boss"], "route": r["chapter"],
         "summary": CHAPTER.format(theme=theme)},
        {"id": f"{b}.signoff", "deps": [f"{b}.enemy", f"{b}.vfx", f"{b}.boss", f"{b}.chapter"], "route": "human",
         "summary": SIGNOFF.format(theme=theme)},
    ]
    tp.parse_tickets(plan)
    return plan


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="batch_templates")
    ap.add_argument("batch")
    ap.add_argument("theme")
    ap.add_argument("out", help="batch folder (plan.json is written inside) or a .json file path; refuses to overwrite")
    ap.add_argument("--enemies", type=int, default=6)
    ap.add_argument("--vfx", type=int, default=8)
    ap.add_argument("--balance", default=str(sc.DEFAULT_BALANCE), help="game balance.json for number ranges; \"none\" to skip")
    a = ap.parse_args(argv)
    try:
        try:
            scale = None if a.balance == "none" else sc.derive(Path(a.balance))
        except (ValueError, KeyError, TypeError) as ex:  # bad JSON, bad encoding or wrong shape
            raise tp.PlanError(f"--balance {a.balance} is not a valid balance.json: {type(ex).__name__}: {ex}")
        plan = content_pack(a.batch, a.theme, a.enemies, a.vfx, scale=scale)
        out = Path(a.out)
        if out.is_dir() or out.suffix.lower() != ".json":
            out = out / "plan.json"  # a batch folder: wave_runner reads <batch>/plan.json
        out.parent.mkdir(parents=True, exist_ok=True)
        with open(out, "x", encoding="utf-8") as f:
            json.dump(plan, f, ensure_ascii=False, indent=2)
    except (tp.PlanError, OSError) as ex:
        print(json.dumps({"error": str(ex)}, ensure_ascii=False))
        return 2
    print(json.dumps({"written": str(out), "batch": str(out.parent), "tickets": [p["id"] for p in plan],
                      "longest_summary": max(len(p["summary"]) for p in plan)}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
