"""Autopilot step with the fake Foreman: answer -> AI review -> next wave, and reject -> repair."""
import json
import unittest

import autopilot as ap
from test_checks import enemy, fence
from test_wave_runner import Base

PLAN = [{"id": "E", "deps": [], "route": "dsh_codearts", "summary": "[check:enemy] 敌人"},
        {"id": "B", "deps": ["E"], "route": "antigravity", "summary": "首领"}]
OK = '{"verdict": "accept", "score": 8, "problems": []}'
NO = '{"verdict": "reject", "score": 3, "problems": ["太弱"]}'


class Auto(Base):
    def setUp(self):
        super().setUp()
        self.w.close()
        (self.batch / "plan.json").write_text(json.dumps(PLAN, ensure_ascii=False), encoding="utf-8")
        self.w = self.make(); self.approve()
        self.logs = []

    def step(self):
        return ap.step(self.w, "owner", 2, self.fake, self.logs.append)

    def finish_reviews(self, *outs):
        for (job, agent, label, _), out in zip([x for x in self.fake.launched if x[2].startswith("REVIEW")][-2:], outs):
            self.fake.finish(job, model=None, out=out)

    def test_flow(self):
        self.step()                                   # sends E
        self.fake.finish(self.job("E"), model=None, out=fence([enemy()]))
        self.step()                                   # collects E, sends review to antigravity+workbuddy
        rev = [x for x in self.fake.launched if x[2] == "REVIEW-E"]
        self.assertEqual(sorted(x[1] for x in rev), ["antigravity", "workbuddy"])
        self.finish_reviews(OK, NO)
        self.step()                                   # reject -> retry -> resend E attempt 2
        self.assertTrue(any(l.startswith("RETRY E") for l in self.logs))
        self.fake.finish(self.job("E"), model=None, out=fence([enemy()]))
        self.step()
        self.finish_reviews(OK, OK)
        st = self.step()                              # accept -> B sent
        states = {t["id"]: t["state"] for t in st["tickets"]}
        self.assertEqual(states, {"E": "accepted", "B": "dispatched"})
        self.assertEqual(ap.reviewers_for("antigravity"), ["workbuddy", "dsh_codearts"])


class WorkerDown(Auto):
    def test_worker_failure_is_not_retried(self):
        self.step()
        self.fake.finish(self.job("E"), status="failed", code=3, model=None)
        st = self.step()
        self.assertTrue(any(l.startswith("WORKER-DOWN E") for l in self.logs))
        self.assertEqual({t["id"]: t["attempt"] for t in st["tickets"]}["E"], 1)
        self.assertIn("worker unavailable", ap.finished(st, 2, {"E": (), "B": ("E",)}))
        ap.INFRA.clear()


if __name__ == "__main__":
    unittest.main()