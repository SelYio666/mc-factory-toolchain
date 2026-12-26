"""Carry an accepted ticket into a new batch."""
import json
import shutil
import unittest

import toolchain_plan as tp
from test_wave_runner import PLAN, Base
from wave_runner import WaveRunner


class Carry(Base):
    def setUp(self):
        super().setUp()
        self.approve(); self.w.send()
        self.fake.finish(self.job("A"), out="甲"); self.fake.finish(self.job("B"), model=None, out="乙")
        self.w.collect(); self.w.review("A", "owner", True)
        self.new = self.batch.parent / "batch2"; self.new.mkdir()

    def make_new(self, plan):
        (self.new / "plan.json").write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
        n = WaveRunner(self.new, self.runs, self.fake, alive=lambda p: p == 111, launch_wait=0)
        n.approve(n.fp, "owner")
        return n

    def test_carry_then_downstream_runs(self):
        plan = [dict(p) for p in PLAN]; plan[1]["summary"] = "重写面板"
        n = self.make_new(plan)
        r = n.carry(self.batch, "A")
        self.assertEqual(r["reviewer"], "owner")
        st = {t["id"]: t["state"] for t in n.status()["tickets"]}
        self.assertEqual(st["A"], "accepted")
        self.assertTrue(n.check_accepted("A")["ok"])
        with self.assertRaises(tp.StateError):
            n.carry(self.batch, "B")  # B not accepted in the old batch
        n.close()

    def test_changed_summary_refused(self):
        plan = [dict(p) for p in PLAN]; plan[0]["summary"] = "改过的状态机"
        n = self.make_new(plan)
        with self.assertRaises(tp.StateError):
            n.carry(self.batch, "A")
        self.assertEqual({t["id"]: t["state"] for t in n.status()["tickets"]}["A"], "pending")
        n.close()

    def test_tampered_old_answer_refused(self):
        (self.batch / "outputs" / "A-a1.txt").write_text("偷改", encoding="utf-8")
        n = self.make_new(PLAN)
        with self.assertRaises(tp.StateError):
            n.carry(self.batch, "A")
        n.close()


if __name__ == "__main__":
    unittest.main()