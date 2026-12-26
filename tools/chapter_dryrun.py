"""Walk an exported factory_chapter.json the same way FactoryChapter.java does, without the game.

Every choice branch is tried. A run fails if it reaches a node whose `requires` are not met, a missing node,
a dead end that is not `complete`, a loop, or a wave/boss with an enemy the export does not contain.

  python chapter_dryrun.py <export dir>
"""
from __future__ import annotations

import itertools
import json
import sys
from pathlib import Path


def walk(chapter: dict, enemies: set[str], choices: list[int]) -> dict:
    nodes = {n["id"]: n for n in chapter["nodes"]}
    rewards = {r["id"]: r for r in chapter["rewards"]}
    keys, claimed, path, picks = set(), [], [], iter(choices)
    cur, used_choices = chapter["startNode"], []
    while True:
        n = nodes.get(cur)
        if n is None:
            return {"ok": False, "why": f"missing node {cur}", "path": path}
        if cur in path:
            return {"ok": False, "why": f"loop at {cur}", "path": path}
        path.append(cur)
        need = [r for r in n.get("requires", []) if r not in keys]
        if need:
            return {"ok": False, "why": f"{cur} needs {need}", "path": path}
        if n["kind"] == "collect" and n.get("keyItem"):
            keys.add(n["keyItem"])
        if n["kind"] in ("wave", "boss"):
            bad = [e for e in n.get("enemyIds", []) if e not in enemies]
            if bad:
                return {"ok": False, "why": f"{cur} spawns unknown {bad}", "path": path}
            if not n.get("enemyIds"):
                return {"ok": False, "why": f"{cur} is a fight with no enemies", "path": path}
        rid = n.get("rewardId")
        if rid:
            key = rewards[rid]["claimKey"]
            if key not in claimed:
                claimed.append(key)
        if n["kind"] == "complete":
            return {"ok": True, "path": path, "rewards": claimed, "choices": used_choices}
        nxt = n.get("next", [])
        if not nxt:
            return {"ok": False, "why": f"dead end at {cur}", "path": path}
        if n["kind"] == "choice":
            i = next(picks, 0)
            if i >= len(nxt):
                return {"ok": False, "why": f"choice {i} out of range at {cur}", "path": path}
            used_choices.append(i)
            cur = nxt[i]
        else:
            cur = nxt[0]  # Java takes the first exit for non-choice nodes


def dryrun(export_dir: Path) -> dict:
    d = Path(export_dir) / "assets" / "mc_cast"
    many = d / "factory_chapters.json"
    chapters = json.loads(many.read_text(encoding="utf-8")) if many.is_file() else \
        [json.loads((d / "factory_chapter.json").read_text(encoding="utf-8"))]
    enemies = set(json.loads((d / "balance.json").read_text(encoding="utf-8"))["enemies"])
    res = [dryrun_one(c, enemies) for c in chapters]
    return {"chapters": res, "ok": all(r["ok"] for r in res)} if len(res) > 1 else res[0]


def dryrun_one(chapter: dict, enemies: set[str]) -> dict:
    widths = [len(n["next"]) for n in chapter["nodes"] if n["kind"] == "choice"]
    runs = [walk(chapter, enemies, list(c)) for c in itertools.product(*[range(w) for w in widths])] or \
           [walk(chapter, enemies, [])]
    return {"chapter": chapter["id"], "branches": len(runs), "ok": all(r["ok"] for r in runs), "runs": runs}


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print(json.dumps({"error": "usage: chapter_dryrun.py <export folder>"}))
        return 2
    d = Path(argv[0]) / "assets" / "mc_cast"
    if not (d / "factory_chapters.json").is_file() and not (d / "factory_chapter.json").is_file():
        print(json.dumps({"error": f"no factory_chapter(s).json under {d}; pass an export folder "
                                   "(the examples folder is one level above tools: ../examples/export-volt1)"}))
        return 2
    try:
        res = dryrun(Path(argv[0]))
    except (OSError, ValueError, KeyError, TypeError) as ex:
        print(json.dumps({"error": f"bad export in {argv[0]}: {type(ex).__name__}: {ex}"}, ensure_ascii=False))
        return 2
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
