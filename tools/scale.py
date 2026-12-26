"""Number ranges taken from the real game's balance.json, so model answers use the game's scale.

The ranges go into the approved summary as a tag, for example
  [scale:normal.hp=320-480;normal.atk=65-106;normal.def=18-62]
so they are covered by the plan fingerprint and read back by the checks.
Factory field `atk` maps to the game's `power`.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

DEFAULT_BALANCE = Path(__file__).resolve().parents[1] / "assets" / "balance.json"
FIELDS = {"hp": "hp", "atk": "power", "def": "def", "shield": "shield"}
TAG_RE = re.compile(r"\[scale:([a-z0-9_.=;\-]+)\]")
LOW, HIGH = 0.5, 1.5  # allowed band around the game's own min..max


def derive(balance_path: Path = DEFAULT_BALANCE) -> dict:
    data = json.loads(Path(balance_path).read_bytes().decode("utf-8-sig"))
    tiers: dict[str, dict[str, list[float]]] = {}
    for e in data["enemies"].values():
        t = tiers.setdefault(e["type"], {})
        for ours, theirs in FIELDS.items():
            t.setdefault(ours, []).append(float(e[theirs]))
        t.setdefault("tell", []).extend(float(p["tell"]) for p in e["pattern"])
        t.setdefault("interval", []).append(float(e["interval"]))
    return {tier: {k: (min(v), max(v)) for k, v in vals.items()} for tier, vals in tiers.items()}


def _n(x: float) -> str:
    return str(int(x)) if float(x).is_integer() else f"{x:g}"


def tag(scale: dict, tiers: list[str]) -> str:
    parts = [f"{t}.{k}={_n(lo)}-{_n(hi)}" for t in tiers for k, (lo, hi) in scale[t].items() if k not in ("tell", "interval")]
    return "[scale:" + ";".join(parts) + "]"


def hint(scale: dict, tiers: list[str]) -> str:
    names = {"normal": "普通", "elite": "精英", "boss": "首领"}
    out = []
    for t in tiers:
        s = scale[t]
        out.append(f"{names.get(t, t)} hp {_n(s['hp'][0])}-{_n(s['hp'][1])}、atk {_n(s['atk'][0])}-{_n(s['atk'][1])}、"
                   f"def {_n(s['def'][0])}-{_n(s['def'][1])}、shield {_n(s['shield'][0])}-{_n(s['shield'][1])}、"
                   f"预警 {_n(s['tell'][0])}-{_n(s['tell'][1])} 刻、出手周期 {_n(s['interval'][0])}-{_n(s['interval'][1])} 刻")
    return ("数值必须贴近现有游戏：" + "；".join(out) + "。出手周期指各招式 durationTicks+cooldownTicks 的平均。"
            "单招 atk×damageMul 不要超过该档 atk 上限的 1.5 倍。")


def parse(summary: str) -> dict:
    m = TAG_RE.search(summary or "")
    if not m:
        return {}
    out: dict[str, dict[str, tuple[float, float]]] = {}
    for part in m.group(1).split(";"):
        key, rng = part.split("=")
        tier, field = key.split(".")
        lo, hi = rng.split("-")
        out.setdefault(tier, {})[field] = (float(lo), float(hi))
    return out


def violations(item: dict, tier: str, scale: dict) -> list[str]:
    bad = []
    for field, (lo, hi) in scale.get(tier, {}).items():
        v = item.get(field)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            if not (lo * LOW <= v <= hi * HIGH):
                bad.append(f"{field}={_n(v)} is far from game {tier} range {_n(lo)}-{_n(hi)}")
    return bad
