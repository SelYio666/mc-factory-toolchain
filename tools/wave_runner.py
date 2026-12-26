"""Multi-ticket production loop over PlanStore and Foreman (P0-05/06/07/08/11, P1-05).

Batch folder layout:
  plan.json            reviewed ticket list (id/deps/route/summary)
  state/plan.sqlite    PlanStore state machine
  state/usage.sqlite   usage ledger
  sends/               one launch log per attempt
  work/<id>-a<n>/      empty read-only cwd per attempt
  outputs/<id>-a<n>.txt raw answer, copied from Foreman

Rules kept from earlier batches:
  * a human approves the plan fingerprint; nothing runs before that
  * at most 2 external jobs at once, counted across ALL Foreman jobs on this machine
  * workers get allow_write=false and an empty folder; kiro must report claude-opus-5.5
  * results land in `review`; only a named human moves them to `accepted`
  * no automatic retry or route switch; a lost launch becomes `uncertain` for a human to settle
"""
from __future__ import annotations

import argparse
import html
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import checks  # noqa: E402
import config  # noqa: E402
import foreman_io as fio  # noqa: E402
import toolchain_plan as tp  # noqa: E402
from usage_ledger import UsageLedger  # noqa: E402

ROUTE_MODEL = {"kiro": "claude-opus-5.5", "antigravity": None, "dsh_codearts": None}
GLOBAL_LIMIT = 2
MAX_PROMPT = 12000  # Foreman CLI passes the prompt on the command line; Windows caps it near 32k
SEND_ACTOR, COLLECT_ACTOR = "wave", "foreman"


class WaveRunner:
    def __init__(self, batch: Path, runs: Path, launcher=None, *, alive=fio.pid_alive,
                 clock=time.time, launch_wait=30.0, lease_sec=600.0, timeout_sec=900):
        self.base = Path(batch).resolve()
        self.runs = Path(runs)
        self.launcher = launcher
        self._clock = clock
        self.alive = alive
        self.launch_wait = launch_wait
        self.lease_sec = lease_sec
        self.timeout_sec = timeout_sec
        raw = json.loads((self.base / "plan.json").read_bytes().decode("utf-8-sig"))
        self.tickets = tp.parse_tickets(raw)
        self.fp = tp.plan_fingerprint(self.tickets)
        self.text = {t["id"]: t["summary"] for t in raw}
        self.raw = raw
        (self.base / "state").mkdir(exist_ok=True)
        self.store = tp.PlanStore(str(self.base / "state" / "plan.sqlite"), clock=clock)
        self.ledger = UsageLedger(str(self.base / "state" / "usage.sqlite"))

    def close(self):
        self.store.close()
        self.ledger.close()

    # ---------- helpers ----------
    def _status(self):
        st = self.store.status()
        if st["fingerprint"] not in (None, self.fp):
            raise tp.PlanError("plan.json changed after loading; make a new batch folder instead")
        return st

    def _work(self, tid, attempt) -> Path:
        return self.base / "work" / f"{tid}-a{attempt}"

    def _rows(self):
        return {t["id"]: t for t in self._status()["tickets"]}

    # ---------- plan ----------
    def preview(self, prompts: bool = False) -> dict:
        out = self._preview()
        if prompts:  # the approved summaries; upstream answers are appended only at send time
            out["prompts"] = {t.id: self.text[t.id] for t in self.tickets}
        return out

    def _preview(self) -> dict:
        waves, done = [], set()
        left = {t.id: set(t.deps) for t in self.tickets}
        while left:
            ready = sorted(k for k, d in left.items() if d <= done)
            waves.append(ready)
            done |= set(ready)
            for k in ready:
                del left[k]
        return {"fingerprint": self.fp, "tickets": len(self.tickets),
                "external": sum(t.route in tp.EXTERNAL_ROUTES for t in self.tickets),
                "waves": waves, "next": "approve <fingerprint> <human name>"}

    def approve(self, fingerprint: str, who: str) -> dict:
        if fingerprint != self.fp:
            raise tp.StateError("fingerprint does not match plan.json")
        self.store.load_plan(self.raw)
        self.store.approve_plan(fingerprint, who)
        return {"approved": True, "fingerprint": self.fp}

    # ---------- send ----------
    def send(self, dry_run: bool = False) -> dict:
        st = self._status()
        if not st["approved"]:
            raise tp.StateError("plan not approved")
        state = {t["id"]: t["state"] for t in st["tickets"]}
        busy = fio.active_jobs(self.runs, self.alive)
        free = max(0, min(GLOBAL_LIMIT - len(busy), st["external_limit"] - st["external_active"]))
        ready = [t for t in self.tickets if t.route in tp.EXTERNAL_ROUTES and state[t.id] == tp.PENDING
                 and all(state[d] == tp.ACCEPTED for d in t.deps)]
        report = {"global_active": busy, "free_slots": free, "ready": [t.id for t in ready], "sent": [],
                  "dry_run": dry_run, "lost": [], "blocked": []}
        if dry_run or self.launcher is None:
            report["dry_run"] = True
            return report
        for t in ready[:free]:
            pkt = self.store.reserve_next(SEND_ACTOR, lease_sec=self.lease_sec, ticket_id=t.id)
            if pkt is None:
                continue
            if fio.sha256(self.text[t.id].encode("utf-8")) != pkt["summary_sha256"]:
                raise tp.StateError(f"{t.id}: prompt hash differs from approved plan")
            try:
                prompt = self.compose(t.id, pkt)
            except tp.StateError as ex:
                self.store.mark_failed(t.id, pkt["token"], SEND_ACTOR, str(ex))
                report["blocked"].append({"ticket": t.id, "reason": str(ex)})
                continue
            cwd = self._work(t.id, pkt["attempt"])
            cwd.mkdir(parents=True, exist_ok=False)
            log = self.base / "sends" / f"{t.id}-a{pkt['attempt']}.log"
            log.parent.mkdir(exist_ok=True)
            with (self.base / "sends" / f"{t.id}-a{pkt['attempt']}.prompt.txt").open("xb") as f:
                f.write(prompt.encode("utf-8"))
            self.launcher(t.route, prompt, cwd, t.id, ROUTE_MODEL.get(t.route), self.timeout_sec, log)
            job = fio.wait_launch_id(log, self.launch_wait)
            if job is None:
                report["lost"].append(t.id)  # lease expiry turns this into `uncertain`; never resent blindly
                continue
            self.store.register_external_id(t.id, pkt["token"], job, SEND_ACTOR)
            report["sent"].append({"ticket": t.id, "job_id": job, "attempt": pkt["attempt"]})
        return report

    def compose(self, tid: str, pkt: dict) -> str:
        """Approved summary + every accepted upstream answer, each checked against the digest the reviewer saw."""
        parts = [self.text[tid]]
        if pkt["deps"]:
            rows = self._rows()
            parts.append("\n\n---\n以下是上游工单已由真人验收的结果，供你参考。不要重做这些工作。")
            for dep in pkt["deps"]:
                f = self.base / "outputs" / f"{dep['id']}-a{rows[dep['id']]['attempt']}.txt"
                if not f.is_file() or fio.sha256(f.read_bytes()) != dep["result_digest"]:
                    raise tp.StateError(f"accepted output of {dep['id']} is missing or changed")
                parts.append(f"\n\n### {dep['id']}\n" + f.read_bytes().decode("utf-8", "replace").strip())
        prev = self.base / "outputs" / f"{tid}-a{pkt['attempt'] - 1}.check.json"
        if pkt["attempt"] > 1 and prev.is_file():
            rep = json.loads(prev.read_text(encoding="utf-8"))
            if not rep["ok"]:
                parts.append("\n\n---\n你上一次的答卷没有通过自动检查。请重新完整作答，并修正这些问题：\n"
                             + "\n".join(f"- {e[:200]}" for e in rep["errors"]))
        rev = self.base / "reviews" / f"{tid}-a{pkt['attempt'] - 1}"
        verdicts = sorted(rev.glob("round*/verdict.json")) if pkt["attempt"] > 1 and rev.is_dir() else []
        if verdicts:
            v = json.loads(verdicts[-1].read_text(encoding="utf-8"))
            if not v["accept"]:
                seen, items = set(), []
                for name, r in sorted(v["reviewers"].items()):
                    for p in r.get("problems") or []:
                        if p not in seen:
                            seen.add(p)
                            items.append(f"- [{name}] {str(p)[:240]}")
                parts.append("\n\n---\n你上一次的答卷没有通过 AI 验收。请重新完整作答，逐条解决这些问题：\n"
                             + "\n".join(items[:16]))
        prompt = "".join(parts)
        if len(prompt) > MAX_PROMPT:
            raise tp.StateError(f"prompt with upstream results is {len(prompt)} chars, over {MAX_PROMPT};"
                                " shorten the upstream answers in a new plan version")
        return prompt

    def _known(self, t) -> dict:
        """Ids from accepted upstream enemy/boss answers, so checks can catch references to things that don't exist."""
        rows, known = self._rows(), {"enemy": [], "boss": []}
        for d in t.deps:
            kind = checks.tag_of(self.text[d])
            f = self.base / "outputs" / f"{d}-a{rows[d]['attempt']}.txt"
            if kind in known and rows[d]["state"] == tp.ACCEPTED and f.is_file():
                known[kind] += checks.ids_from(kind, f.read_bytes().decode("utf-8", "replace"))
        return known

    def _sent_prompt_sha(self, t, attempt) -> str:
        f = self.base / "sends" / f"{t.id}-a{attempt}.prompt.txt"
        return fio.sha256(f.read_bytes()) if f.is_file() else t.summary_sha256

    # ---------- collect ----------
    def _check(self, t, row, rec) -> str | None:
        """Return a failure reason, or None when the receipt is acceptable for human review."""
        if rec["agent"] != t.route or rec["label"] != t.id or rec["allow_write"] is not False:
            return "receipt does not belong to this ticket"
        if str(Path(rec["cwd"] or "").resolve()).lower() != str(self._work(t.id, row["attempt"]).resolve()).lower():
            return "receipt ran in another folder"
        if fio.sha256(rec["prompt"]) != self._sent_prompt_sha(t, row["attempt"]):
            return "sent prompt differs from approved summary"
        if rec["status"] != "done" or rec["exit_code"] != 0 or rec["error"]:
            return f"job ended {rec['status']} exit={rec['exit_code']}"
        want = ROUTE_MODEL.get(t.route)
        if want and rec["model"] != want:
            return f"model {rec['model']!r} is not {want}"
        if not rec["output"].strip():
            return "empty answer"
        return None

    def collect(self) -> dict:
        rows = self._rows()
        report = {"review": [], "failed": [], "running": []}
        for t in self.tickets:
            row = rows[t.id]
            if row["state"] != tp.DISPATCHED:
                continue
            rec = fio.read_job(self.runs, row["external_id"], self.alive)
            if rec is None or rec["status"] == "running":
                report["running"].append(t.id)
                continue
            # status "unknown" = owner process gone without result.json; it can no longer finish, so it fails
            pkt = self.store.handoff_packet(t.id)
            self.ledger.record(t.id, row["attempt"], rec)
            why = self._check(t, row, rec)
            if why:
                self.store.mark_failed(t.id, pkt["token"], COLLECT_ACTOR, why)
                report["failed"].append({"ticket": t.id, "reason": why})
                continue
            out = self.base / "outputs" / f"{t.id}-a{row['attempt']}.txt"
            out.parent.mkdir(exist_ok=True)
            if not out.exists():
                out.write_bytes(rec["output"])
            elif out.read_bytes() != rec["output"]:
                raise tp.StateError(f"{out} already exists with different content")
            kind = checks.tag_of(self.text[t.id])
            if kind:
                res = checks.run_check(kind, rec["output"].decode("utf-8", "replace"), self._known(t),
                                       checks.sc.parse(self.text[t.id]))
                rp = out.with_suffix(".check.json")
                rp.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
                if not res["ok"]:
                    why = f"auto check {kind}: {res['error_count']} problems, see {rp.name}"
                    self.store.mark_failed(t.id, pkt["token"], COLLECT_ACTOR, why)
                    report["failed"].append({"ticket": t.id, "reason": why, "errors": res["errors"][:5]})
                    continue
            self.store.submit_result(t.id, pkt["token"], fio.sha256(rec["output"]), COLLECT_ACTOR)
            report["review"].append({"ticket": t.id, "output": str(out)})
        return report

    def submit_local(self, tid, file: Path) -> dict:
        """script/human tickets: record a local result file so a human can review it like any other."""
        t = next((x for x in self.tickets if x.id == tid), None)
        if t is None or t.route in tp.EXTERNAL_ROUTES:
            raise tp.StateError("only script or human tickets are submitted locally")
        data = Path(file).read_bytes()
        if not data.strip():
            raise tp.StateError("empty result file")
        pkt = self.store.reserve_next("local", ticket_id=tid)
        if pkt is None:
            raise tp.StateError("ticket is not ready (state or dependencies)")
        out = self.base / "outputs" / f"{tid}-a{pkt['attempt']}.txt"
        out.parent.mkdir(exist_ok=True)
        out.write_bytes(data)
        self.store.submit_result(tid, pkt["token"], fio.sha256(data), "local")
        return {"ticket": tid, "state": tp.REVIEW, "sha256": fio.sha256(data)}

    def carry(self, old_batch: Path, tid: str) -> dict:
        """Reuse a ticket accepted in an older batch: same id, route, summary and deps, answer unchanged.
        Goes through the normal states (reserve -> bind -> submit -> review) and keeps the original reviewer."""
        old = WaveRunner(Path(old_batch), self.runs, None)
        try:
            old.check_accepted(tid)
            ot = next(t for t in old.tickets if t.id == tid)
            nt = next((t for t in self.tickets if t.id == tid), None)
            if nt is None or (nt.route, nt.summary_sha256, nt.deps) != (ot.route, ot.summary_sha256, ot.deps):
                raise tp.StateError(f"{tid} differs between the batches; it has to be redone, not carried")
            rec = json.loads((old.base / "state" / "accepted" / f"{tid}.json").read_text(encoding="utf-8"))
            src = old.base / "outputs" / f"{tid}-a{rec['attempt']}.txt"
            data = src.read_bytes()
        finally:
            old.close()
        pkt = self.store.reserve_next("carry", ticket_id=tid)
        if pkt is None:
            raise tp.StateError(f"{tid} is not ready here (state, dependencies or external slots)")
        out = self.base / "outputs" / f"{tid}-a{pkt['attempt']}.txt"
        out.parent.mkdir(exist_ok=True)
        with out.open("xb") as f:
            f.write(data)
        chk = src.with_suffix(".check.json")
        if chk.is_file():
            out.with_suffix(".check.json").write_bytes(chk.read_bytes())
        if nt.route in tp.EXTERNAL_ROUTES:
            self.store.register_external_id(tid, pkt["token"], rec["external_id"], "carry")
        self.store.submit_result(tid, pkt["token"], fio.sha256(data), "carry")
        self.review(tid, rec["reviewer"], True, f"carried from {Path(old_batch).name}: {rec.get('note', '')}"[:400])
        return {"ticket": tid, "from": str(old_batch), "reviewer": rec["reviewer"], "sha256": fio.sha256(data)}

    # ---------- human decisions ----------
    def review(self, tid, who, accept: bool, note=""):
        """P0-04: an accept also writes a record that binds plan fingerprint, answer hash and reviewer."""
        self.store.review(tid, who, accept, note)
        if accept:
            row = self._rows()[tid]
            out = self.base / "outputs" / f"{tid}-a{row['attempt']}.txt"
            ev = [e for e in self.store.events(tid) if e["to_state"] == tp.REVIEW][-1]
            digest = fio.sha256(out.read_bytes()) if out.is_file() else None
            rec = {"plan_fingerprint": self.fp, "ticket": tid, "attempt": row["attempt"],
                   "external_id": row["external_id"], "result_sha256": digest, "reviewer": who,
                   "accepted_at": self._clock(), "submitted_at": ev["ts"], "note": note}
            d = self.base / "state" / "accepted"
            d.mkdir(exist_ok=True)
            with (d / f"{tid}.json").open("x", encoding="utf-8") as f:
                json.dump(rec, f, ensure_ascii=False, indent=2)
        return {"ticket": tid, "accepted": accept}

    def check_accepted(self, tid, file: Path | None = None) -> dict:
        """Gate for anything downstream (merge, pack): the plan and the file must be exactly what was accepted."""
        rec_path = self.base / "state" / "accepted" / f"{tid}.json"
        if not rec_path.is_file():
            raise tp.StateError(f"{tid} has no acceptance record")
        rec = json.loads(rec_path.read_text(encoding="utf-8"))
        row = self._rows()[tid]
        if rec["plan_fingerprint"] != self.fp or row["state"] != tp.ACCEPTED:
            raise tp.StateError(f"{tid}: plan changed or ticket no longer accepted")
        f = Path(file) if file else self.base / "outputs" / f"{tid}-a{rec['attempt']}.txt"
        if not f.is_file() or fio.sha256(f.read_bytes()) != rec["result_sha256"]:
            raise tp.StateError(f"{tid}: file differs from what {rec['reviewer']} accepted")
        return {"ticket": tid, "ok": True, "reviewer": rec["reviewer"]}

    def retry(self, tid, who, note="human requeue"):
        """P0-08: a failed ticket goes back to pending only by a named human. Same approved text."""
        self.store.resolve_failure(tid, who, "requeue", note)
        return {"ticket": tid, "state": tp.PENDING}

    def abandon(self, tid, who, note="human abandon"):
        self.store.resolve_failure(tid, who, "abandon", note)
        return {"ticket": tid, "state": tp.ABANDONED}

    def recover(self) -> dict:
        moved = self.store.recover()
        rows = self._rows()
        hints = {}
        for t in self.tickets:
            row = rows[t.id]
            if row["state"] == tp.UNCERTAIN:
                hints[t.id] = fio.find_by_label(self.runs, t.id, self._work(t.id, row["attempt"]))
        return {"now_uncertain": moved, "matching_jobs": hints,
                "next": "resolve <id> <human> --job <job_id>  or  resolve <id> <human> --not-sent"}

    def resolve(self, tid, who, job=None):
        if job is not None:
            row = self._rows()[tid]
            if job not in fio.find_by_label(self.runs, tid, self._work(tid, row["attempt"])):
                raise tp.StateError("that job did not run this ticket attempt")
        self.store.resolve_uncertain(tid, who, job)
        return {"ticket": tid, "bound": job}

    # ---------- loop + status ----------
    def tick(self) -> dict:
        return {"recover": self.store.recover(), "collect": self.collect(), "send": self.send()}

    def status(self) -> dict:
        st = self._status()
        st["usage"] = self.ledger.summary()
        st["execution"] = "foreman-cli" if self.launcher else "plan-only"
        if not st["approved"] and not st["tickets"]:
            # not loaded yet: show the plan so tickets don't look missing
            st["plan_fingerprint"] = self.fp
            st["plan_tickets"] = [{"id": t.id, "route": t.route, "deps": list(t.deps), "state": "not-approved"}
                                  for t in self.tickets]
            st["next"] = "preview, then approve <fingerprint> <human name>"
        return st

    def html(self) -> str:
        st = self.status()
        e = html.escape
        rows = "".join(
            f"<tr><td>{e(t['id'])}</td><td>{e(t['route'])}</td><td class='{e(t['state'])}'>{e(t['state'])}</td>"
            f"<td>{t['attempt']}</td><td>{e(t['external_id'] or '')}</td><td>{'yes' if t['blocked'] else ''}</td></tr>"
            for t in st["tickets"])
        rows += "".join(  # not approved yet: show the plan so the page is not empty
            f"<tr><td>{e(t['id'])}</td><td>{e(t['route'])}</td><td class='not-approved'>not-approved</td>"
            f"<td>0</td><td></td><td>{'yes' if t['deps'] else ''}</td></tr>"
            for t in st.get("plan_tickets", []))
        u = st["usage"]
        return ("<!doctype html><meta charset='utf-8'><title>MC-Factory batch</title>"
                "<style>body{font:14px sans-serif;margin:24px}td,th{padding:4px 10px;border-bottom:1px solid #ccc}"
                ".accepted{color:#080}.failed,.uncertain{color:#b00}.review{color:#a60}</style>"
                f"<h1>Batch {e(self.base.name)}</h1><p>fingerprint {e(str(st['fingerprint'])[:16])} · "
                f"approved {st['approved']} · external {st['external_active']}/{st['external_limit']}</p>"
                "<table><tr><th>ticket</th><th>route</th><th>state</th><th>try</th><th>job</th><th>blocked</th></tr>"
                f"{rows}</table><p>jobs {u['jobs']} · credits {u['known_credits']} (known {e(u['credit_coverage'])})</p>"
                "<p>Read-only page. Decisions go through wave_runner.py.</p>")


def open_batch(batch: Path, runs: Path, launcher=None):
    """(WaveRunner, None) or (None, one-line error). Shared by every CLI that opens a batch."""
    if not (Path(batch) / "plan.json").is_file():
        hint = " (that is a file; pass the folder that holds plan.json)" if Path(batch).is_file() else ""
        return None, f"no plan.json in batch folder {batch}{hint}"
    try:
        return WaveRunner(Path(batch), Path(runs), launcher), None
    except (tp.PlanError, ValueError, OSError) as ex:  # JSONDecodeError and UnicodeDecodeError are ValueErrors
        return None, f"bad plan.json in {batch}: {ex}"


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="wave_runner")
    p.add_argument("batch")
    p.add_argument("--runs", default=str(config.load_paths().foreman / "runs"))
    p.add_argument("--live", action="store_true", help="allow send/tick to start real Foreman jobs")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("preview"); s.add_argument("--prompts", action="store_true", help="also print each ticket's prompt")
    s = sub.add_parser("approve"); s.add_argument("fingerprint"); s.add_argument("who")
    s = sub.add_parser("send"); s.add_argument("--dry-run", action="store_true")
    sub.add_parser("collect"); sub.add_parser("tick"); sub.add_parser("recover")
    s = sub.add_parser("submit-local"); s.add_argument("ticket"); s.add_argument("file")
    s = sub.add_parser("check-accepted"); s.add_argument("ticket"); s.add_argument("--file")
    s = sub.add_parser("carry"); s.add_argument("old_batch"); s.add_argument("ticket")
    s = sub.add_parser("review"); s.add_argument("ticket"); s.add_argument("who")
    s.add_argument("verdict", choices=["accept", "reject"]); s.add_argument("--note", default="")
    for name in ("retry", "abandon"):
        s = sub.add_parser(name); s.add_argument("ticket"); s.add_argument("who")
    s = sub.add_parser("resolve"); s.add_argument("ticket"); s.add_argument("who")
    g = s.add_mutually_exclusive_group(required=True); g.add_argument("--job"); g.add_argument("--not-sent", action="store_true")
    s = sub.add_parser("status"); s.add_argument("--html")
    a = p.parse_args(argv)
    w, err = open_batch(Path(a.batch), Path(a.runs), fio.cli_launcher() if a.live else None)
    if err:
        print(json.dumps({"error": err}, ensure_ascii=False))
        return 2
    try:
        c = a.cmd
        if c == "preview": out = w.preview(a.prompts)
        elif c == "approve": out = w.approve(a.fingerprint, a.who)
        elif c == "send": out = w.send(a.dry_run)
        elif c == "collect": out = w.collect()
        elif c == "tick": out = w.tick()
        elif c == "recover": out = w.recover()
        elif c == "submit-local": out = w.submit_local(a.ticket, Path(a.file))
        elif c == "check-accepted": out = w.check_accepted(a.ticket, a.file)
        elif c == "carry": out = w.carry(Path(a.old_batch), a.ticket)
        elif c == "review": out = w.review(a.ticket, a.who, a.verdict == "accept", a.note)
        elif c == "retry": out = w.retry(a.ticket, a.who)
        elif c == "abandon": out = w.abandon(a.ticket, a.who)
        elif c == "resolve": out = w.resolve(a.ticket, a.who, None if a.not_sent else a.job)
        else:
            out = w.status()
            if a.html:
                Path(a.html).parent.mkdir(parents=True, exist_ok=True)
                Path(a.html).write_text(w.html(), encoding="utf-8")
                out = {"html": a.html, **out}
    except (tp.PlanError, tp.StateError, ValueError, OSError) as ex:
        print(json.dumps({"error": str(ex)}, ensure_ascii=False))
        return 2
    finally:
        w.close()
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
