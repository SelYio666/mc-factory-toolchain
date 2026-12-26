"""Delegated AI acceptance with the fake Foreman."""
import json
import unittest

import ai_review as ar
import toolchain_plan as tp
from test_checks import enemy, fence
from test_wave_runner import Base

PLAN = [{"id": "E", "deps": [], "route": "dsh_codearts", "summary": "[check:enemy] 敌人"}]
OK = '分析……\n{"verdict": "accept", "score": 8, "problems": [], "notes": "可用"}'
NO = '{"verdict": "reject", "score": 3, "problems": ["太弱"], "notes": "不行"}'


class Review(Base):
    def setUp(self):
        super().setUp()
        self.w.close()
        (self.batch / "plan.json").write_text(json.dumps(PLAN, ensure_ascii=False), encoding="utf-8")
        self.w = self.make()
        self.approve(); self.w.send()
        self.fake.finish(self.job("E"), model=None, out=fence([enemy()]))
        self.w.collect()

    def send(self, routes=("antigravity", "workbuddy")):
        return ar.send(self.w, "E", list(routes), self.fake, "实机 PASS", launch_wait=0)

    def finish(self, r, *outs):
        for (route, job), out in zip(sorted(r["jobs"].items()), outs):
            if out is None:
                self.fake.finish(job, status="failed", code=1, model=None)
            else:
                self.fake.finish(job, model="claude-opus-5.5" if route == "kiro" else None, out=out)

    def test_panel_accepts(self):
        r = self.send()
        sent = (self.runs / r["jobs"]["antigravity"] / "prompt.txt").read_bytes().decode()
        self.assertIn("frost_grunt", sent); self.assertIn("实机 PASS", sent)
        self.assertEqual(ar.collect(self.w, "E", "owner")["waiting"], ["antigravity", "workbuddy"])
        self.finish(r, OK, OK)
        out = ar.collect(self.w, "E", "owner")
        self.assertTrue(out["accepted"])
        rec = json.loads((self.batch / "state" / "accepted" / "E.json").read_text(encoding="utf-8"))
        self.assertEqual(rec["reviewer"], "ai-panel.owner")
        self.assertIn("antigravity:accept", rec["note"])

    def test_one_reject_rejects(self):
        r = self.send(); self.finish(r, OK, NO)
        self.assertFalse(ar.collect(self.w, "E", "owner")["accepted"])
        self.assertEqual(self.state("E"), "failed")

    def test_unreadable_reply_rejects(self):
        r = self.send(); self.finish(r, OK, "我觉得还行")
        self.assertFalse(ar.collect(self.w, "E", "owner")["accepted"])

    def test_unavailable_reviewer_keeps_review_and_allows_new_round(self):
        r = self.send(); self.finish(r, OK, None)
        out = ar.collect(self.w, "E", "owner")
        self.assertFalse(out["decided"]); self.assertEqual(self.state("E"), "review")
        r2 = self.send(("antigravity", "kiro"))
        self.assertTrue((self.batch / "reviews" / "E-a1" / "round2").is_dir())
        self.finish(r2, OK, OK)
        self.assertTrue(ar.collect(self.w, "E", "owner")["accepted"])

    def test_refusals(self):
        for routes in (("antigravity",), ("dsh_codearts", "antigravity"), ("antigravity", "claude")):
            with self.assertRaises(tp.StateError):
                self.send(routes)
        self.send()
        with self.assertRaises(tp.StateError):
            self.send()  # round still open


if __name__ == "__main__":
    unittest.main()
