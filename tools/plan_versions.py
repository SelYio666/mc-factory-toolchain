"""P0-09 plan versions and rollback.

A project folder holds one batch folder per version (v1, v2, ...) and versions.json.
A new version never touches an older folder. Rollback only moves the `current` pointer,
and refuses when the target folder, its plan or any accepted answer no longer matches.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import foreman_io as fio  # noqa: E402
import toolchain_plan as tp  # noqa: E402


def _index(project: Path) -> dict:
    f = project / "versions.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {"current": None, "versions": []}


def _save(project: Path, idx: dict) -> None:
    tmp = project / "versions.json.tmp"
    tmp.write_text(json.dumps(idx, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(project / "versions.json")


def _fp(plan: list) -> str:
    return tp.plan_fingerprint(tp.parse_tickets(plan))


def new_version(project: Path, plan_file: Path, note: str = "") -> dict:
    project = Path(project)
    project.mkdir(parents=True, exist_ok=True)
    plan = json.loads(Path(plan_file).read_bytes().decode("utf-8-sig"))
    fp = _fp(plan)
    idx = _index(project)
    if any(v["fingerprint"] == fp for v in idx["versions"]):
        raise tp.PlanError("an existing version already has this exact plan")
    n = max((v["n"] for v in idx["versions"]), default=0) + 1
    d = project / f"v{n}"
    d.mkdir(exist_ok=False)
    (d / "plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    idx["versions"].append({"n": n, "dir": d.name, "fingerprint": fp, "created": time.time(), "note": note})
    idx["current"] = n
    _save(project, idx)
    return {"version": n, "dir": str(d), "fingerprint": fp, "next": "wave_runner.py <dir> preview"}


def verify_version(project: Path, n: int) -> dict:
    idx = _index(Path(project))
    v = next((x for x in idx["versions"] if x["n"] == n), None)
    if v is None:
        raise tp.StateError(f"no version {n}")
    d = Path(project) / v["dir"]
    if not (d / "plan.json").is_file():
        raise tp.StateError(f"v{n}: plan.json is missing")
    if _fp(json.loads((d / "plan.json").read_bytes().decode("utf-8-sig"))) != v["fingerprint"]:
        raise tp.StateError(f"v{n}: plan.json was edited after the version was made")
    accepted = 0
    for rec_file in sorted((d / "state" / "accepted").glob("*.json")) if (d / "state" / "accepted").is_dir() else []:
        rec = json.loads(rec_file.read_text(encoding="utf-8"))
        out = d / "outputs" / f"{rec['ticket']}-a{rec['attempt']}.txt"
        if rec["plan_fingerprint"] != v["fingerprint"] or not out.is_file() \
                or fio.sha256(out.read_bytes()) != rec["result_sha256"]:
            raise tp.StateError(f"v{n}: accepted answer of {rec['ticket']} is missing or changed")
        accepted += 1
    return {"version": n, "dir": str(d), "ok": True, "accepted_checked": accepted}


def rollback(project: Path, to: int) -> dict:
    project = Path(project)
    res = verify_version(project, to)
    idx = _index(project)
    old = idx["current"]
    idx["current"] = to
    _save(project, idx)
    return {"from": old, "to": to, "dir": res["dir"], "accepted_checked": res["accepted_checked"]}


def current_dir(project: Path) -> Path:
    idx = _index(Path(project))
    if idx["current"] is None:
        raise tp.StateError("no versions yet")
    return Path(project) / next(v["dir"] for v in idx["versions"] if v["n"] == idx["current"])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="plan_versions")
    ap.add_argument("project")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("new"); s.add_argument("plan"); s.add_argument("--note", default="")
    s = sub.add_parser("verify"); s.add_argument("n", type=int)
    s = sub.add_parser("rollback"); s.add_argument("--to", type=int, required=True)
    sub.add_parser("list")
    a = ap.parse_args(argv)
    try:
        p = Path(a.project)
        if a.cmd == "new": out = new_version(p, Path(a.plan), a.note)
        elif a.cmd == "verify": out = verify_version(p, a.n)
        elif a.cmd == "rollback": out = rollback(p, a.to)
        else: out = _index(p)
    except (tp.PlanError, tp.StateError, FileExistsError) as ex:
        print(json.dumps({"error": str(ex)}, ensure_ascii=False))
        return 2
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
