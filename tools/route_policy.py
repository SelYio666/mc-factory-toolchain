"""P0-02 route policy: turn task specs (category + complexity) into a plan.json for wave_runner.

Unknown category or complexity is an error. Nothing falls back to another line on its own.
A route listed under `paid_routes` is refused unless the owner also lists it under `allowed_paid`.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import toolchain_plan as tp  # noqa: E402

LEVELS = ("low", "high")
DEFAULT_POLICY = Path(__file__).resolve().parent / "route_policy.json"


class PolicyError(ValueError):
    pass


def load_policy(path: Path = DEFAULT_POLICY) -> dict:
    p = json.loads(Path(path).read_bytes().decode("utf-8-sig"))
    cats = p.get("categories")
    if not isinstance(cats, dict) or not cats:
        raise PolicyError("policy needs a non-empty categories table")
    paid, allowed = set(p.get("paid_routes", [])), set(p.get("allowed_paid", []))
    if not allowed <= paid:
        raise PolicyError("allowed_paid may only name routes listed in paid_routes")
    for name, row in cats.items():
        if not isinstance(row, dict) or set(row) != set(LEVELS):
            raise PolicyError(f"category {name} must map exactly low and high")
        for lvl, route in row.items():
            if route not in tp.ROUTES:
                raise PolicyError(f"{name}.{lvl}: unknown route {route!r}")
    return p


def route_for(policy: dict, category: str, complexity: str) -> str:
    row = policy["categories"].get(category)
    if row is None:
        raise PolicyError(f"unknown category {category!r}; add it to the policy first")
    if complexity not in LEVELS:
        raise PolicyError(f"complexity must be one of {LEVELS}")
    route = row[complexity]
    if route in policy.get("paid_routes", []) and route not in policy.get("allowed_paid", []):
        raise PolicyError(f"{route} is a paid route and is not allowed by the owner")
    return route


def build_plan(specs: list, policy: dict) -> list[dict]:
    """specs: [{id, deps, summary, category, complexity} | {id, deps, summary, route}] -> plan.json list."""
    plan = []
    for s in specs:
        if not isinstance(s, dict):
            raise PolicyError("each spec must be an object")
        if "route" in s:
            if "category" in s or "complexity" in s:
                raise PolicyError(f"{s.get('id')}: give route or category, not both")
            route = s["route"]
            if route in policy.get("paid_routes", []) and route not in policy.get("allowed_paid", []):
                raise PolicyError(f"{route} is a paid route and is not allowed by the owner")
        else:
            route = route_for(policy, s.get("category"), s.get("complexity"))
        plan.append({"id": s.get("id"), "deps": s.get("deps", []), "route": route, "summary": s.get("summary")})
    tp.parse_tickets(plan)  # same checks wave_runner will run
    return plan


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="route_policy")
    ap.add_argument("specs")
    ap.add_argument("out", help="plan.json to write; refuses to overwrite")
    ap.add_argument("--policy", default=str(DEFAULT_POLICY))
    a = ap.parse_args(argv)
    try:
        plan = build_plan(json.loads(Path(a.specs).read_bytes().decode("utf-8-sig")), load_policy(Path(a.policy)))
        with open(a.out, "x", encoding="utf-8") as f:
            json.dump(plan, f, ensure_ascii=False, indent=2)
    except (PolicyError, tp.PlanError, FileExistsError) as ex:
        print(json.dumps({"error": str(ex)}, ensure_ascii=False))
        return 2
    print(json.dumps({"written": a.out, "routes": {p["id"]: p["route"] for p in plan}}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
