"""Modular map / room connectivity, overlap, and POI reachability validator for MC-Factory."""
from __future__ import annotations
from collections import deque
from typing import Any

from core.io_util import require


def _aabb_overlap(a: dict[str, Any], b: dict[str, Any]) -> bool:
    ax1, az1, ax2, az2 = a["x"], a["z"], a["x"] + a["w"], a["z"] + a["d"]
    bx1, bz1, bx2, bz2 = b["x"], b["z"], b["x"] + b["w"], b["z"] + b["d"]
    return (ax1 < bx2 and ax2 > bx1) and (az1 < bz2 and az2 > bz1)


def _point_in_room(pt: list[float], room: dict[str, Any]) -> bool:
    x, _y, z = pt
    return room["x"] <= x <= room["x"] + room["w"] and room["z"] <= z <= room["z"] + room["d"]


def validate_map_layout(layout: dict[str, Any]) -> dict[str, Any]:
    """Checks room overlaps, corridor connectivity, spawn/POI containment, and reachability."""
    rooms = layout.get("rooms", [])
    corridors = layout.get("corridors", [])
    pois = layout.get("pois", [])
    spawn_room = layout.get("spawnRoom")
    require(bool(rooms), "map layout must define at least one room", category="schema_error")

    rooms_by = {r["id"]: r for r in rooms}
    require(len(rooms_by) == len(rooms), "duplicate room id in map layout", category="duplicate_id")

    issues: list[dict[str, str]] = []
    # Overlap check
    for i in range(len(rooms)):
        for j in range(i + 1, len(rooms)):
            if _aabb_overlap(rooms[i], rooms[j]):
                issues.append({
                    "kind": "room_overlap",
                    "detail": f"rooms '{rooms[i]['id']}' and '{rooms[j]['id']}' overlap in XZ plane",
                })

    # Connectivity graph
    adj: dict[str, list[str]] = {r["id"]: [] for r in rooms}
    for c in corridors:
        a, b = c.get("from"), c.get("to")
        if a not in rooms_by or b not in rooms_by:
            issues.append({"kind": "broken_corridor", "detail": f"corridor {a} -> {b} references missing room"})
            continue
        adj[a].append(b)
        if c.get("bidirectional", True):
            adj[b].append(a)

    reachable: set[str] = set()
    if spawn_room in rooms_by:
        q = deque([spawn_room])
        while q:
            cur = q.popleft()
            if cur in reachable:
                continue
            reachable.add(cur)
            for nxt in adj[cur]:
                if nxt not in reachable:
                    q.append(nxt)
    else:
        issues.append({"kind": "missing_spawn_room", "detail": f"spawnRoom '{spawn_room}' not in rooms"})

    unreachable = sorted(set(rooms_by) - reachable)
    for u in unreachable:
        issues.append({"kind": "unreachable_room", "detail": f"room '{u}' unreachable from spawn '{spawn_room}'"})

    # POI containment (spawn/npc/interact/checkpoint/boss/safe_zone)
    for p in pois:
        rid = p.get("roomId")
        if rid not in rooms_by:
            issues.append({"kind": "poi_missing_room", "detail": f"POI '{p.get('id')}' references missing room '{rid}'"})
            continue
        if not _point_in_room(p["coords"], rooms_by[rid]):
            issues.append({
                "kind": "poi_out_of_bounds",
                "detail": f"POI '{p.get('id')}' ({p['coords']}) outside room '{rid}' XZ bounds",
            })

    return {
        "mapId": layout.get("id", "unknown"),
        "rooms": len(rooms),
        "corridors": len(corridors),
        "pois": len(pois),
        "reachableRooms": len(reachable),
        "unreachableRooms": unreachable,
        "issues": issues,
        "passed": len(issues) == 0,
    }
