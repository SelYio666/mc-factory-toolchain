"""Delegated acceptance: other AIs review an answer in `review` state, then their joint verdict is recorded.

The owner asked for this (2026-12-25: "交给其他ai验收"). Rules:
  * at least 2 reviewers on different routes; none of them may be the route that wrote the answer
  * every reviewer must return a parseable verdict; one reject (or one unreadable reply) means reject
  * the acceptance record names the panel and the owner who delegated, e.g. reviewer "ai-panel.owner",
    and the note lists every reviewer job, so it is never mistaken for a human sign-off
  * reviewers run read-only in empty folders, at most 2 external jobs machine-wide, no automatic retry

  python ai_review.py <batch> send <ticket> --routes antigravity,dsh_codearts [--evidence file]
  python ai_review.py <batch> collect <ticket> --owner <name>
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import checks  # noqa: E402
import foreman_io as fio  # noqa: E402
import toolchain_plan as tp  # noqa: E402
from wave_runner import MAX_PROMPT, WaveRunner, open_batch  # noqa: E402

REVIEW_ROUTES = ("antigravity", "dsh_codearts", "kiro", "workbuddy")

PROMPT = """你是独立验收员。另一个 AI 按下面的任务写了答卷，自动检查已经跑过。请判断这份答卷能不能用于 Minecraft 动作 RPG 模组。不要使用任何工具，不要改写答卷。

## 原任务
{summary}

## 答卷
{answer}

## 自动检查报告（摘要）
{check}

## 其他证据
{evidence}

## 你要看的
1. 是否完整满足原任务的每条要求（数量、字段、取值范围、主题）。
2. 数值是否合理：和任务里给的游戏范围比，是否偏强或偏弱；预警、出手、冷却在 20 刻/秒下是否能读、能躲。
3. 名字和设计是否贴主题，彼此是否有区分，有没有明显重复或空洞。
4. 自动检查不会发现的问题。

## 输出
最后一行只输出一个 JSON 对象，不要代码块：
{{"verdict": "accept" 或 "reject", "score": 1到10的整数, "problems": ["问题，没有就空数组"], "notes": "一句话总结"}}
只要有一条会影响使用的问题，就判 reject。"""


def _paths(w: WaveRunner, tid: str):
    row = w._rows()[tid]
    if row["state"] != tp.REVIEW:
        raise tp.StateError(f"{tid} is {row['state']}, not waiting for review")
    out = w.base / "outputs" / f"{tid}-a{row['attempt']}.txt"
    return row, out, out.with_suffix(".check.json")


def build_prompt(w: WaveRunner, tid: str, evidence: str = "") -> str:
    row, out, chk = _paths(w, tid)
    check = "（这一单没有自动检查）"
    if chk.is_file():
        c = json.loads(chk.read_text(encoding="utf-8"))
        check = json.dumps({k: c[k] for k in ("ok", "kind", "items", "error_count", "errors")}, ensure_ascii=False)
    p = PROMPT.format(summary=w.text[tid], answer=out.read_bytes().decode("utf-8", "replace").strip(),
                      check=check, evidence=evidence.strip() or "（无）")
    if len(p) > MAX_PROMPT:
        raise tp.StateError(f"review prompt is {len(p)} chars, over {MAX_PROMPT}")
    return p


def send(w: WaveRunner, tid: str, routes: list[str], launcher, evidence: str = "", launch_wait=30.0) -> dict:
    if len(set(routes)) < 2 or any(r not in REVIEW_ROUTES for r in routes):
        raise tp.StateError(f"need 2+ different reviewer routes from {REVIEW_ROUTES}")
    writer = next(t.route for t in w.tickets if t.id == tid)
    if writer in routes:
        raise tp.StateError(f"{writer} wrote this answer and cannot review it")
    row, _, _ = _paths(w, tid)
    prompt = build_prompt(w, tid, evidence)
    base = w.base / "reviews" / f"{tid}-a{row['attempt']}"
    rounds = sorted(base.glob("round*")) if base.is_dir() else []
    if rounds and not (rounds[-1] / "unavailable.json").is_file():
        raise tp.StateError(f"{rounds[-1]} is still open; a new round is allowed only after a reviewer was unavailable")
    rdir = base / f"round{len(rounds) + 1}"
    busy = fio.active_jobs(w.runs, w.alive)
    if len(busy) + len(routes) > 2:
        raise tp.StateError(f"{len(busy)} external jobs already running; at most 2 machine-wide")
    rdir.mkdir(parents=True)
    (rdir / "prompt.txt").write_bytes(prompt.encode("utf-8"))
    sent = {}
    for r in routes:
        cwd = rdir / r
        cwd.mkdir()
        log = rdir / f"{r}.send.log"
        launcher(r, prompt, cwd, f"REVIEW-{tid}", "claude-opus-5.5" if r == "kiro" else None, 900, log)
        job = fio.wait_launch_id(log, launch_wait)
        sent[r] = job
    (rdir / "jobs.json").write_text(json.dumps(sent, indent=2), encoding="utf-8")
    return {"ticket": tid, "attempt": row["attempt"], "jobs": sent}


def _valid_verdict(v) -> bool:
    """verdict accept|reject, score int 1-10, problems a list of strings (required, may be empty),
    notes optional but a string when present."""
    return (isinstance(v, dict) and v.get("verdict") in ("accept", "reject")
            and isinstance(v.get("score"), int) and not isinstance(v.get("score"), bool) and 1 <= v["score"] <= 10
            and isinstance(v.get("problems"), list) and all(isinstance(p, str) for p in v["problems"])
            and isinstance(v.get("notes", ""), str))


def parse_verdict(text: str) -> dict | None:
    """The last complete JSON object with a valid verdict, score 1-10 and a list of string problems.

    Uses a real JSON decoder, so braces inside strings are fine. Anything else is unreadable (-> reject).
    """
    dec = json.JSONDecoder()
    found = None
    for i, ch in enumerate(text):
        if ch != "{":
            continue
        try:
            v, _ = dec.raw_decode(text, i)
        except json.JSONDecodeError:
            continue
        if _valid_verdict(v):
            found = v
    return found


def collect(w: WaveRunner, tid: str, owner: str) -> dict:
    row, _, _ = _paths(w, tid)
    base = w.base / "reviews" / f"{tid}-a{row['attempt']}"
    rdir = sorted(base.glob("round*"))[-1]
    jobs = json.loads((rdir / "jobs.json").read_text(encoding="utf-8"))
    prompt_sha = fio.sha256((rdir / "prompt.txt").read_bytes())
    results, waiting = {}, []
    for route, job in jobs.items():
        if job is None:
            results[route] = {"verdict": None, "unavailable": "review job id was not captured", "job": None}
            continue
        rec = fio.read_job(w.runs, job, w.alive)
        if rec is None or rec["status"] == "running":
            waiting.append(route)
            continue
        problems = []
        if rec["agent"] != route or rec["label"] != f"REVIEW-{tid}" or rec["allow_write"] is not False:
            problems.append("receipt does not match this review")
        if fio.sha256(rec["prompt"]) != prompt_sha:
            problems.append("reviewer saw a different prompt")
        if rec["status"] != "done" or rec["exit_code"] != 0:
            results[route] = {"verdict": None, "unavailable": f"job ended {rec['status']} exit={rec['exit_code']}", "job": job}
            continue
        if route == "kiro" and rec["model"] != "claude-opus-5.5":
            problems.append(f"kiro model {rec['model']!r}")
        text = rec["output"].decode("utf-8", "replace")
        (rdir / f"{route}.answer.txt").write_text(text, encoding="utf-8")
        w.ledger.record(f"REVIEW-{tid}", row["attempt"], rec, source="ai_review")
        v = parse_verdict(text) if not problems else None
        if v is None:
            results[route] = {"verdict": "reject", "problems": problems or ["no readable verdict JSON"], "job": job}
        else:
            results[route] = {**v, "job": job}
    if waiting:
        return {"ticket": tid, "waiting": waiting, "done": sorted(results)}
    down = {k: v for k, v in results.items() if v.get("verdict") is None}
    if down:
        (rdir / "unavailable.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
        return {"ticket": tid, "decided": False, "unavailable": down,
                "next": "send again with other routes; the ticket stays in review"}
    accept = all(r["verdict"] == "accept" for r in results.values())
    note = "; ".join(f"{k}:{v['verdict']}:{v.get('job')}:score={v.get('score')}" for k, v in sorted(results.items()))
    who = f"ai-panel.{owner}"
    (rdir / "verdict.json").write_text(json.dumps({"accept": accept, "delegated_by": owner, "reviewers": results},
                                                  ensure_ascii=False, indent=2), encoding="utf-8")
    w.review(tid, who, accept, note)
    return {"ticket": tid, "accepted": accept, "reviewer": who, "reviews": results}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="ai_review")
    ap.add_argument("batch")
    ap.add_argument("--runs", default=str(fio.DEFAULT_FOREMAN / "runs"))
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("send"); s.add_argument("ticket"); s.add_argument("--routes", required=True)
    s.add_argument("--evidence")
    s = sub.add_parser("collect"); s.add_argument("ticket"); s.add_argument("--owner", required=True)
    s = sub.add_parser("prompt"); s.add_argument("ticket"); s.add_argument("--evidence")
    a = ap.parse_args(argv)
    w, err = open_batch(Path(a.batch), Path(a.runs), None)
    if err:
        print(json.dumps({"error": err}, ensure_ascii=False))
        return 2
    try:
        ev = Path(a.evidence).read_text(encoding="utf-8") if getattr(a, "evidence", None) else ""
        if a.cmd == "send":
            out = send(w, a.ticket, a.routes.split(","), fio.cli_launcher(), ev)
        elif a.cmd == "collect":
            out = collect(w, a.ticket, a.owner)
        else:
            out = {"chars": len(build_prompt(w, a.ticket, ev))}
    except (tp.PlanError, tp.StateError, ValueError, OSError) as ex:
        print(json.dumps({"error": str(ex)}, ensure_ascii=False))
        return 2
    finally:
        w.close()
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
