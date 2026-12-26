"""Run a batch to the end with delegated AI acceptance (owner's instruction, 2026-12-25).

Each loop:  recover -> collect answers -> collect finished AI reviews -> send AI reviews -> retry rejected
            tickets (up to --max-repairs) -> send next wave.
Stops when nothing external is left: every external ticket is accepted or abandoned, or waits on a human ticket,
or a ticket used up its repairs, or --minutes runs out. Never accepts human/script tickets.

  python autopilot.py <batch> --owner owner --minutes 25
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ai_review as ar  # noqa: E402
import foreman_io as fio  # noqa: E402
import toolchain_plan as tp  # noqa: E402
from wave_runner import WaveRunner, open_batch  # noqa: E402

POOL = ("antigravity", "workbuddy", "dsh_codearts")
INFRA: set[str] = set()  # tickets whose worker failed to run; never auto-retried


def reviewers_for(writer: str) -> list[str]:
    return [r for r in POOL if r != writer][:2]


def _open_round(w, tid, attempt):
    base = w.base / "reviews" / f"{tid}-a{attempt}"
    rounds = sorted(base.glob("round*")) if base.is_dir() else []
    if not rounds:
        return None, 0
    last = rounds[-1]
    closed = (last / "verdict.json").is_file() or (last / "unavailable.json").is_file()
    return (None if closed else last), len(rounds)


def step(w: WaveRunner, owner: str, max_repairs: int, launcher, log) -> dict:
    who = f"ai-panel.{owner}"
    w.store.recover()
    got = w.collect()
    for f in got["failed"]:
        log(f"FAIL {f['ticket']}: {f['reason']}")
    rows = w._rows()
    for t in w.tickets:
        if t.route not in tp.EXTERNAL_ROUTES:
            continue
        row = rows[t.id]
        if row["state"] == tp.REVIEW:
            open_round, n = _open_round(w, t.id, row["attempt"])
            if open_round is not None:
                res = ar.collect(w, t.id, owner)
                if "accepted" in res:
                    log(f"REVIEW {t.id} a{row['attempt']}: {'ACCEPT' if res['accepted'] else 'REJECT'} "
                        + ", ".join(f"{k}={v['verdict']}/{v.get('score')}" for k, v in res["reviews"].items()))
                elif res.get("decided") is False:
                    log(f"REVIEW {t.id}: reviewer unavailable {list(res['unavailable'])}")
            elif n < 2:
                if len(fio.active_jobs(w.runs, w.alive)) == 0:
                    ar.send(w, t.id, reviewers_for(t.route), launcher)
                    log(f"REVIEW-SENT {t.id} a{row['attempt']} -> {reviewers_for(t.route)}")
            else:
                log(f"STUCK {t.id}: two review rounds without a verdict")
    rows = w._rows()
    for t in w.tickets:
        row = rows[t.id]
        if t.route in tp.EXTERNAL_ROUTES and row["state"] == tp.FAILED and row["attempt"] <= max_repairs:
            last = [e for e in w.store.events(t.id) if e["to_state"] == tp.FAILED][-1]["note"]
            if not (last.startswith("auto check") or last.startswith("ai-panel") or ":reject:" in last
                    or last.startswith("antigravity:") or last.startswith("workbuddy:") or last.startswith("dsh_codearts:")):
                # the worker itself failed (relay down, login, quota): rewriting will not help, so do not spend repairs
                INFRA.add(t.id)
                log(f"WORKER-DOWN {t.id}: {last}; not retrying, fix the worker and run `wave_runner.py retry`")
                continue
            w.retry(t.id, who, f"autopilot repair {row['attempt']}")
            log(f"RETRY {t.id} -> attempt {row['attempt'] + 1}")
    sent = w.send()
    for s in sent["sent"]:
        log(f"SENT {s['ticket']} a{s['attempt']} {s['job_id']}")
    for b in sent["blocked"]:
        log(f"BLOCKED {b['ticket']}: {b['reason']}")
    return w.status()


def finished(st: dict, max_repairs: int, deps: dict | None = None) -> str | None:
    deps = deps or {}
    ext = [t for t in st["tickets"] if t["route"] in tp.EXTERNAL_ROUTES]
    if all(t["state"] in (tp.ACCEPTED, tp.ABANDONED) for t in ext):
        return "all external tickets settled"
    if any(t["state"] == tp.UNCERTAIN for t in ext):
        return "a send is uncertain; a human must resolve it"
    states = {t["id"]: t["state"] for t in st["tickets"]}
    moving = any(t["state"] in (tp.RESERVED, tp.DISPATCHED, tp.REVIEW) for t in ext)
    ready = any(t["state"] == tp.PENDING and all(states[d] == tp.ACCEPTED for d in deps.get(t["id"], ()))
                for t in ext)
    retryable = any(t["state"] == tp.FAILED and t["attempt"] <= max_repairs and t["id"] not in INFRA for t in ext)
    if not (moving or ready or retryable):
        down = [t["id"] for t in ext if t["state"] == tp.FAILED and t["id"] in INFRA]
        if down:
            return f"worker unavailable for {down}; fix it, then retry by hand"
        used = [t["id"] for t in ext if t["state"] == tp.FAILED]
        return f"no ticket can move; used up repairs: {used}" if used else "waiting on human tickets"
    return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="autopilot")
    ap.add_argument("batch")
    ap.add_argument("--owner", required=True)
    ap.add_argument("--minutes", type=float, default=25)
    ap.add_argument("--max-repairs", type=int, default=2)
    ap.add_argument("--every", type=float, default=20)
    ap.add_argument("--runs", default=str(fio.DEFAULT_FOREMAN / "runs"))
    a = ap.parse_args(argv)
    w0, err = open_batch(Path(a.batch), Path(a.runs), None)  # fail fast with one line, before any job starts
    if err:
        print(json.dumps({"error": err}, ensure_ascii=False))
        return 2
    w0.close()
    logf = Path(a.batch) / "autopilot.log"

    def log(msg):
        line = time.strftime("%H:%M:%S ") + msg
        print(line, flush=True)
        with logf.open("a", encoding="utf-8") as f:
            f.write(line + "\n")

    launcher = fio.cli_launcher()
    end = time.monotonic() + a.minutes * 60
    last = None
    while True:
        w = WaveRunner(Path(a.batch), Path(a.runs), launcher)
        try:
            st = step(w, a.owner, a.max_repairs, launcher, log)
            deps = {t.id: t.deps for t in w.tickets}
        finally:
            w.close()
        snap = {t["id"]: (t["state"], t["attempt"]) for t in st["tickets"]}
        if snap != last:
            log("STATE " + json.dumps(snap, ensure_ascii=False))
            last = snap
        why = finished(st, a.max_repairs, deps)
        if why:
            log("STOP " + why)
            return 0
        if time.monotonic() > end:
            log("STOP time limit; run again to continue")
            return 0
        time.sleep(a.every)


if __name__ == "__main__":
    raise SystemExit(main())
