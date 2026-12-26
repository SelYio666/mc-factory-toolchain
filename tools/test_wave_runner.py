"""Offline tests: a fake Foreman writes run folders the same shape as the real one. No model is called."""
import json
import tempfile
import unittest
from pathlib import Path

import foreman_io as fio
import toolchain_plan as tp
from usage_ledger import UsageLedger
from wave_runner import WaveRunner

LIVE_PID, DEAD_PID = 111, 222


def alive(pid):
    return pid == LIVE_PID


class FakeForeman:
    def __init__(self, runs: Path):
        self.runs, self.n, self.launched, self.silent = runs, 0, [], False

    def __call__(self, agent, prompt, cwd, label, model, timeout, log: Path):
        self.n += 1
        job = f"job-fake{self.n}-a{self.n}"
        self.launched.append((job, agent, label, model))
        d = self.runs / job
        d.mkdir(parents=True)
        (d / "meta.json").write_text(json.dumps(dict(id=job, agent=agent, label=label, cwd=str(cwd),
                                                     allowWrite=False, model=model, ownerPid=LIVE_PID,
                                                     startedAt="2026-12-24T11:16:32.654Z")), encoding="utf8")
        (d / "prompt.txt").write_bytes(prompt.encode("utf-8"))
        log.write_text("" if self.silent else f"已派单 {job} → {agent}\n", encoding="utf8")

    def finish(self, job, status="done", code=0, model="claude-opus-5.5", credits=1.5, out="答卷"):
        d = self.runs / job
        (d / "stdout.log").write_bytes(out.encode("utf-8"))
        res = dict(status=status, exitCode=code, durationMs=1000, error=None)
        if model is not None:
            res["model"] = model
        if credits is not None:
            res["credits"] = credits
        (d / "result.json").write_text(json.dumps(res), encoding="utf8")


PLAN = [
    {"id": "A", "deps": [], "route": "kiro", "summary": "写状态机"},
    {"id": "B", "deps": [], "route": "antigravity", "summary": "写面板"},
    {"id": "C", "deps": ["A", "B"], "route": "kiro", "summary": "合并复核"},
    {"id": "D", "deps": ["C"], "route": "human", "summary": "真人试玩"},
]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.batch, self.runs = root / "batch", root / "runs"
        self.batch.mkdir(); self.runs.mkdir()
        (self.batch / "plan.json").write_text(json.dumps(PLAN, ensure_ascii=False), encoding="utf8")
        self.fake = FakeForeman(self.runs)
        self.now = [1000.0]
        self.w = self.make()

    def make(self, launcher="fake"):
        return WaveRunner(self.batch, self.runs, self.fake if launcher == "fake" else launcher, alive=alive,
                          clock=lambda: self.now[0], launch_wait=0.0, lease_sec=60)

    def tearDown(self):
        self.w.close()
        self.tmp.cleanup()

    def approve(self):
        self.w.approve(self.w.fp, "owner")

    def state(self, tid):
        return next(t["state"] for t in self.w.status()["tickets"] if t["id"] == tid)

    def job(self, tid):
        return next(t["external_id"] for t in self.w.status()["tickets"] if t["id"] == tid)


class Flow(Base):
    def test_preview_waves(self):
        self.assertEqual(self.w.preview()["waves"], [["A", "B"], ["C"], ["D"]])

    def test_nothing_runs_before_approval(self):
        with self.assertRaises(tp.StateError):
            self.w.send()
        with self.assertRaises(tp.StateError):
            self.w.approve("0" * 64, "owner")

    def test_full_dag(self):
        self.approve()
        r = self.w.send()
        self.assertEqual([s["ticket"] for s in r["sent"]], ["A", "B"])
        self.assertEqual(self.fake.launched[0][3], "claude-opus-5.5")
        self.assertIsNone(self.fake.launched[1][3])
        self.assertEqual(self.w.send()["sent"], [])  # nothing new while both run
        self.fake.finish(self.job("A"))
        self.fake.finish(self.job("B"), model=None, credits=None)
        r = self.w.collect()
        self.assertEqual(sorted(x["ticket"] for x in r["review"]), ["A", "B"])
        self.assertEqual(self.w.send()["sent"], [])  # C waits for human acceptance
        self.w.review("A", "owner", True); self.w.review("B", "owner", True)
        self.assertEqual([s["ticket"] for s in self.w.send()["sent"]], ["C"])
        self.fake.finish(self.job("C"), credits=2.0)
        self.w.collect(); self.w.review("C", "owner", True)
        res = self.batch / "play.txt"; res.write_text("手感可以", encoding="utf8")
        self.w.submit_local("D", res); self.w.review("D", "owner", True)
        st = self.w.status()
        self.assertEqual(st["counts"]["accepted"], 4)
        self.assertEqual(st["usage"]["known_credits"], 3.5)
        self.assertEqual(st["usage"]["credit_coverage"], "2/3")
        self.assertTrue((self.batch / "outputs" / "A-a1.txt").read_bytes() == "答卷".encode())

    def test_global_cap_counts_other_sessions(self):
        other = self.runs / "job-other-x1"; other.mkdir()
        (other / "meta.json").write_text(json.dumps(dict(ownerPid=LIVE_PID)), encoding="utf8")
        dead = self.runs / "job-dead-x2"; dead.mkdir()
        (dead / "meta.json").write_text(json.dumps(dict(ownerPid=DEAD_PID)), encoding="utf8")
        self.approve()
        r = self.w.send()
        self.assertEqual(r["free_slots"], 1)
        self.assertEqual(len(r["sent"]), 1)

    def test_dry_run_reserves_nothing(self):
        self.approve()
        r = self.w.send(dry_run=True)
        self.assertEqual(r["ready"], ["A", "B"])
        self.assertEqual(self.fake.launched, [])
        self.assertEqual(self.state("A"), "pending")

    def test_plan_only_mode_never_launches(self):
        self.w.close(); self.w = self.make(launcher=None)
        self.approve()
        self.assertTrue(self.w.send()["dry_run"])
        self.assertEqual(self.fake.launched, [])

    def test_edited_plan_is_refused(self):
        self.approve(); self.w.close()
        bad = [dict(p) for p in PLAN]; bad[0]["summary"] = "偷改"
        (self.batch / "plan.json").write_text(json.dumps(bad, ensure_ascii=False), encoding="utf8")
        self.w = self.make()
        with self.assertRaises(tp.PlanError):
            self.w.send()


class Rejects(Base):
    def setUp(self):
        super().setUp()
        self.approve()
        self.w.send()

    def test_wrong_kiro_model_fails(self):
        self.fake.finish(self.job("A"), model="claude-haiku")
        r = self.w.collect()
        self.assertIn("model", r["failed"][0]["reason"])
        self.assertEqual(self.state("A"), "failed")
        self.assertEqual(self.w.status()["usage"]["jobs"], 1)  # failed jobs still cost

    def test_tampered_prompt_fails(self):
        j = self.job("A")
        (self.runs / j / "prompt.txt").write_bytes("别的任务".encode())
        self.fake.finish(j)
        self.assertIn("prompt", self.w.collect()["failed"][0]["reason"])

    def test_wrong_folder_fails(self):
        j = self.job("A"); m = json.loads((self.runs / j / "meta.json").read_text(encoding="utf8"))
        m["cwd"] = str(self.batch); (self.runs / j / "meta.json").write_text(json.dumps(m), encoding="utf8")
        self.fake.finish(j)
        self.assertIn("folder", self.w.collect()["failed"][0]["reason"])

    def test_empty_and_nonzero_fail(self):
        self.fake.finish(self.job("A"), out="  ")
        self.fake.finish(self.job("B"), status="failed", code=1, model=None)
        reasons = {x["ticket"]: x["reason"] for x in self.w.collect()["failed"]}
        self.assertIn("empty", reasons["A"]); self.assertIn("failed", reasons["B"])

    def test_orphan_job_fails_instead_of_hanging(self):
        j = self.job("A"); m = json.loads((self.runs / j / "meta.json").read_text(encoding="utf8"))
        m["ownerPid"] = DEAD_PID; (self.runs / j / "meta.json").write_text(json.dumps(m), encoding="utf8")
        self.assertEqual(self.w.collect()["failed"][0]["ticket"], "A")

    def test_running_job_waits(self):
        self.assertEqual(sorted(self.w.collect()["running"]), ["A", "B"])

    def test_retry_needs_human_and_new_folder(self):
        self.fake.finish(self.job("A"), status="failed", code=1)
        self.w.collect()
        with self.assertRaises(tp.StateError):
            self.w.retry("A", "auto")
        self.w.retry("A", "owner")
        self.fake.finish(self.job("B"), model=None)
        self.w.collect()
        r = self.w.send()
        self.assertEqual(r["sent"][0], {"ticket": "A", "job_id": "job-fake3-a3", "attempt": 2})
        self.assertTrue((self.batch / "work" / "A-a2").is_dir())

    def test_bot_cannot_accept(self):
        self.fake.finish(self.job("A")); self.w.collect()
        for who in ("auto", "foreman", "wave"):
            with self.assertRaises(tp.StateError):
                self.w.review("A", who, True)

    def test_collect_twice_is_idempotent(self):
        self.fake.finish(self.job("A")); self.w.collect(); self.w.collect()
        self.assertEqual(self.w.status()["usage"]["jobs"], 1)


class Lost(Base):
    def test_lost_launch_becomes_uncertain_then_human_binds(self):
        self.approve()
        self.fake.silent = True
        r = self.w.send()
        self.assertEqual(sorted(r["lost"]), ["A", "B"])
        self.assertEqual(self.w.send()["sent"], [])  # slots stay held, nothing resent
        self.now[0] += 120
        rec = self.w.recover()
        self.assertEqual(sorted(rec["now_uncertain"]), ["A", "B"])
        self.assertEqual(rec["matching_jobs"]["A"], ["job-fake1-a1"])
        with self.assertRaises(tp.StateError):
            self.w.resolve("A", "owner", "job-fake2-a2")  # B's job cannot be bound to A
        self.w.resolve("A", "owner", "job-fake1-a1")
        self.w.resolve("B", "owner", None)
        self.assertEqual((self.state("A"), self.state("B")), ("dispatched", "pending"))


class Pieces(unittest.TestCase):
    def test_ledger_unknown_is_not_zero(self):
        with tempfile.TemporaryDirectory() as d:
            led = UsageLedger(str(Path(d) / "u.sqlite"))
            rec = dict(job_id="job-a-1", agent="antigravity", model=None, status="done", duration_ms=5, credits=None)
            self.assertTrue(led.record("X", 1, rec)); self.assertFalse(led.record("X", 1, rec))
            with self.assertRaises(ValueError):
                led.record("X", 1, dict(rec, credits=3.0))
            s = led.summary(); led.close()
            self.assertEqual((s["known_credits"], s["credit_coverage"]), (0, "0/1"))

    def test_bad_credits_become_unknown(self):
        with tempfile.TemporaryDirectory() as d:
            j = Path(d) / "job-a-1"; j.mkdir()
            (j / "meta.json").write_text("{}", encoding="utf8")
            for bad in (True, -1, "3"):
                (j / "result.json").write_text(json.dumps(dict(status="done", credits=bad)), encoding="utf8")
                self.assertIsNone(fio.read_job(Path(d), "job-a-1")["credits"])
            with self.assertRaises(ValueError):
                fio.read_job(Path(d), "../etc")

    def test_html_is_read_only_and_escaped(self):
        with tempfile.TemporaryDirectory() as d:
            b = Path(d) / "b"; b.mkdir()
            (b / "plan.json").write_text(json.dumps([{"id": "X", "deps": [], "route": "human",
                                                       "summary": "<script>x</script>"}]), encoding="utf8")
            w = WaveRunner(b, Path(d) / "runs", None)
            page = w.html(); w.close()
            for bad in ("<button", "<form", "<script", "<input"):
                self.assertNotIn(bad, page)


if __name__ == "__main__":
    unittest.main()
