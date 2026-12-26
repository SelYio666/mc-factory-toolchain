"""Chapter / quest / map graph generator, Mermaid flowchart emitter, and softlock detector."""
from __future__ import annotations
from collections import deque
from pathlib import Path
from typing import Any

from core.config import WORK_DIR
from core.io_util import log_event, valid_id, write_json_atomic
from core.schema_check import validate_data, validate_unique_ids

CHAPTER_TEMPLATES = [
    "investigate", "escort", "defend", "chase", "extract",
    "puzzle", "multi_route", "boss_challenge", "timed",
]


def _detect_cycle(nodes_by_id: dict[str, dict[str, Any]]) -> list[str]:
    state: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=done
    cycles: list[str] = []

    def dfs(nid: str, path: list[str]) -> None:
        state[nid] = 1
        for nxt in nodes_by_id.get(nid, {}).get("next", []):
            if nxt not in nodes_by_id:
                continue
            st = state.get(nxt, 0)
            if st == 1:
                cycles.append(" -> ".join(path[path.index(nxt):] + [nxt]))
            elif st == 0:
                dfs(nxt, path + [nxt])
        state[nid] = 2

    for nid in nodes_by_id:
        if state.get(nid, 0) == 0:
            dfs(nid, [nid])
    return cycles


def analyze_chapter(spec: dict[str, Any]) -> dict[str, Any]:
    """Validates chapter graph for softlocks, cycles, unreachable nodes, lost key items, and dup rewards."""
    validate_data(spec, "chapter", source_label=spec.get("id", "<chapter>"))
    valid_id(spec["id"], "chapter.id")
    validate_unique_ids(spec["nodes"], key="id", label=f"chapter:{spec['id']}.nodes")
    validate_unique_ids(spec["rewards"], key="id", label=f"chapter:{spec['id']}.rewards")

    nodes_by = {n["id"]: n for n in spec["nodes"]}
    rewards_by = {r["id"]: r for r in spec["rewards"]}
    key_items_by = {k["id"]: k for k in spec.get("keyItems", [])}
    issues: list[dict[str, str]] = []

    def add_issue(kind: str, detail: str, severity: str = "error") -> None:
        issues.append({"kind": kind, "detail": detail, "severity": severity})

    if spec["startNode"] not in nodes_by:
        add_issue("missing_start", f"startNode '{spec['startNode']}' not in nodes")

    # Broken edges & missing prerequisites
    for n in spec["nodes"]:
        for nxt in n["next"]:
            if nxt not in nodes_by:
                add_issue("broken_edge", f"node '{n['id']}' -> missing node '{nxt}'")
        for req in n.get("requires", []):
            if req not in nodes_by and req not in key_items_by:
                add_issue("missing_prereq", f"node '{n['id']}' requires unknown '{req}'")
        if n.get("rewardId") and n["rewardId"] not in rewards_by:
            add_issue("missing_reward", f"node '{n['id']}' references missing reward '{n['rewardId']}'")
        if n.get("keyItem"):
            ki = key_items_by.get(n["keyItem"])
            if not ki:
                add_issue("undeclared_key_item", f"node '{n['id']}' uses undeclared keyItem '{n['keyItem']}'")
            elif not ki["recoverable"]:
                add_issue("unrecoverable_key_item", f"keyItem '{ki['id']}' is marked non-recoverable (permanent-loss risk)")

    # Duplicate reward claimKeys
    seen_keys: set[str] = set()
    for r in spec["rewards"]:
        if r["claimKey"] in seen_keys:
            add_issue("duplicate_reward_key", f"reward claimKey '{r['claimKey']}' duplicated (double-claim risk)")
        seen_keys.add(r["claimKey"])

    # Reachability from startNode
    reachable: set[str] = set()
    if spec["startNode"] in nodes_by:
        q = deque([spec["startNode"]])
        while q:
            cur = q.popleft()
            if cur in reachable:
                continue
            reachable.add(cur)
            for nxt in nodes_by[cur]["next"]:
                if nxt in nodes_by and nxt not in reachable:
                    q.append(nxt)
    unreachable = sorted(set(nodes_by) - reachable)
    for u in unreachable:
        add_issue("unreachable_node", f"node '{u}' cannot be reached from '{spec['startNode']}'")

    # Softlock: non-terminal node with no outgoing edges
    terminals = [n["id"] for n in spec["nodes"] if n.get("terminal") or n["kind"] == "complete"]
    if not terminals:
        add_issue("no_terminal", "chapter has no terminal/complete node")
    for n in spec["nodes"]:
        if not n["next"] and not n.get("terminal") and n["kind"] != "complete":
            add_issue("softlock_dead_end", f"node '{n['id']}' has no outgoing edges and is not terminal")

    # Cycles
    for cyc in _detect_cycle(nodes_by):
        add_issue("cycle", f"dependency cycle detected: {cyc}")

    # Checkpoints check
    for cp in spec["checkpoints"]:
        if cp not in nodes_by:
            add_issue("missing_checkpoint", f"checkpoint '{cp}' not in nodes")

    # Multiplayer invariants
    mp = spec["multiplayer"]
    if mp["sharedProgress"] and not mp["rejoinSafe"]:
        add_issue("mp_rejoin_risk", "sharedProgress=true requires rejoinSafe=true", severity="warn")

    return {
        "chapterId": spec["id"],
        "title": spec["title"],
        "template": spec["template"],
        "nodeCount": len(spec["nodes"]),
        "reachableCount": len(reachable),
        "unreachableNodes": unreachable,
        "terminalNodes": terminals,
        "issues": issues,
        "passed": all(i["severity"] != "error" for i in issues),
    }


def generate_mermaid(spec: dict[str, Any]) -> str:
    """Emits a Mermaid flowchart for manual chapter structure inspection."""
    lines = ["flowchart TD"]
    for n in spec["nodes"]:
        label = f"{n['id']}: {n['title']} ({n['kind']})".replace('"', "'")
        if n["kind"] in ("start", "complete"):
            lines.append(f'  {n["id"]}(["{label}"])')
        elif n["kind"] == "choice":
            lines.append(f'  {n["id"]}{{"{label}"}}')
        else:
            lines.append(f'  {n["id"]}["{label}"]')
    for n in spec["nodes"]:
        for nxt in n["next"]:
            lines.append(f"  {n['id']} --> {nxt}")
    return "\n".join(lines) + "\n"


def process_chapter(spec: dict[str, Any], out_dir: Path | None = None) -> dict[str, Any]:
    report = analyze_chapter(spec)
    dest = (out_dir or (WORK_DIR / "chapters" / spec["id"])).resolve()
    dest.mkdir(parents=True, exist_ok=True)
    mermaid = generate_mermaid(spec)
    (dest / "flowchart.mmd").write_text(mermaid, encoding="utf-8")
    write_json_atomic(dest / "chapter_report.json", report)
    log_event("chapter_analyzed", {"id": spec["id"], "passed": report["passed"], "issues": len(report["issues"])})
    return {**report, "mermaidFile": str(dest / "flowchart.mmd"), "outputDir": str(dest)}
