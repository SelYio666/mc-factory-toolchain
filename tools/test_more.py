"""Offline tests for upstream hand-off, acceptance records, route policy, versions and asset pack."""
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

import asset_pack as ap
import foreman_io as fio
import plan_versions as pv
import route_policy as rp
import toolchain_plan as tp
from test_wave_runner import Base


class Upstream(Base):
    def run_first_wave(self, a_out="甲的答卷", b_out="乙的答卷"):
        self.approve(); self.w.send()
        self.fake.finish(self.job("A"), out=a_out)
        self.fake.finish(self.job("B"), model=None, out=b_out)
        self.w.collect()
        self.w.review("A", "owner", True); self.w.review("B", "owner", True)

    def test_downstream_gets_accepted_answers(self):
        self.run_first_wave()
        self.w.send()
        sent = (self.runs / self.job("C") / "prompt.txt").read_bytes().decode()
        self.assertTrue(sent.startswith("合并复核"))
        self.assertIn("### A\n甲的答卷", sent); self.assertIn("### B\n乙的答卷", sent)
        self.fake.finish(self.job("C"))
        self.assertEqual(self.w.collect()["review"][0]["ticket"], "C")  # composed prompt passes the check

    def test_changed_upstream_file_blocks_send(self):
        self.run_first_wave()
        (self.batch / "outputs" / "A-a1.txt").write_bytes("偷改".encode())
        r = self.w.send()
        self.assertEqual(r["blocked"][0]["ticket"], "C")
        self.assertEqual(self.state("C"), "failed")
        self.assertEqual(len(self.fake.launched), 2)

    def test_too_long_upstream_blocks(self):
        self.run_first_wave(a_out="字" * 13000)
        self.assertIn("over", self.w.send()["blocked"][0]["reason"])

    def test_acceptance_record_and_gate(self):
        self.run_first_wave()
        rec = json.loads((self.batch / "state" / "accepted" / "A.json").read_text(encoding="utf-8"))
        self.assertEqual((rec["plan_fingerprint"], rec["reviewer"]), (self.w.fp, "owner"))
        self.assertTrue(self.w.check_accepted("A")["ok"])
        other = self.batch / "x.txt"; other.write_text("别的", encoding="utf-8")
        with self.assertRaises(tp.StateError):
            self.w.check_accepted("A", other)
        with self.assertRaises(tp.StateError):
            self.w.check_accepted("C")

    def test_human_result_is_kept_for_downstream(self):
        res = self.batch / "r.txt"; res.write_text("试玩结论", encoding="utf-8")
        self.run_first_wave()
        self.w.send(); self.fake.finish(self.job("C")); self.w.collect(); self.w.review("C", "owner", True)
        self.w.submit_local("D", res)
        self.assertEqual((self.batch / "outputs" / "D-a1.txt").read_text(encoding="utf-8"), "试玩结论")


POLICY = {"categories": {"algo": {"low": "kiro", "high": "kiro"}, "data": {"low": "script", "high": "dsh_codearts"}},
          "paid_routes": ["dsh_codearts"], "allowed_paid": []}


class Routes(unittest.TestCase):
    def test_routes_and_refusals(self):
        plan = rp.build_plan([{"id": "X", "deps": [], "summary": "s", "category": "algo", "complexity": "high"},
                              {"id": "Y", "deps": ["X"], "summary": "s", "route": "human"}], POLICY)
        self.assertEqual([p["route"] for p in plan], ["kiro", "human"])
        for bad in ({"category": "nope", "complexity": "low"}, {"category": "algo", "complexity": "mid"},
                    {"category": "data", "complexity": "high"}, {"route": "dsh_codearts"},
                    {"route": "kiro", "category": "algo"}):
            with self.assertRaises((rp.PolicyError, tp.PlanError)):
                rp.build_plan([dict(id="Z", deps=[], summary="s", **bad)], POLICY)

    def test_owner_can_allow_paid(self):
        p = dict(POLICY, allowed_paid=["dsh_codearts"])
        self.assertEqual(rp.route_for(p, "data", "high"), "dsh_codearts")

    def test_shipped_policy_loads(self):
        self.assertIn("algorithm", rp.load_policy()["categories"])


PLAN1 = [{"id": "A", "deps": [], "route": "human", "summary": "一"}]
PLAN2 = [{"id": "A", "deps": [], "route": "human", "summary": "二"}]


class Versions(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.root = Path(self.tmp.name)
        for name, plan in (("p1.json", PLAN1), ("p2.json", PLAN2)):
            (self.root / name).write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
        self.proj = self.root / "proj"

    def tearDown(self):
        self.tmp.cleanup()

    def test_new_and_rollback(self):
        pv.new_version(self.proj, self.root / "p1.json"); pv.new_version(self.proj, self.root / "p2.json")
        self.assertEqual(pv.current_dir(self.proj).name, "v2")
        with self.assertRaises(tp.PlanError):
            pv.new_version(self.proj, self.root / "p1.json")
        self.assertEqual(pv.rollback(self.proj, 1)["to"], 1)
        self.assertEqual(pv.current_dir(self.proj).name, "v1")

    def test_rollback_refuses_edited_or_missing(self):
        pv.new_version(self.proj, self.root / "p1.json"); pv.new_version(self.proj, self.root / "p2.json")
        (self.proj / "v1" / "plan.json").write_text(json.dumps(PLAN2), encoding="utf-8")
        with self.assertRaises(tp.StateError):
            pv.rollback(self.proj, 1)
        with self.assertRaises(tp.StateError):
            pv.rollback(self.proj, 9)
        self.assertEqual(pv.current_dir(self.proj).name, "v2")

    def test_rollback_checks_accepted_answers(self):
        pv.new_version(self.proj, self.root / "p1.json")
        d = self.proj / "v1"; (d / "outputs").mkdir(); (d / "state" / "accepted").mkdir(parents=True)
        (d / "outputs" / "A-a1.txt").write_text("好", encoding="utf-8")
        fp = pv._index(self.proj)["versions"][0]["fingerprint"]
        (d / "state" / "accepted" / "A.json").write_text(json.dumps(dict(
            plan_fingerprint=fp, ticket="A", attempt=1, result_sha256=fio.sha256("好".encode()))), encoding="utf-8")
        self.assertEqual(pv.verify_version(self.proj, 1)["accepted_checked"], 1)
        (d / "outputs" / "A-a1.txt").write_text("坏", encoding="utf-8")
        with self.assertRaises(tp.StateError):
            pv.verify_version(self.proj, 1)


class Assets(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.root = Path(self.tmp.name) / "res"
        (self.root / "tex").mkdir(parents=True)
        (self.root / "tex" / "a.png").write_bytes(b"png-a"); (self.root / "tex" / "b.png").write_bytes(b"png-b")
        self.m = {"allowed_licenses": ["original", "CC0-1.0"],
                  "assets": [ap.add_entry(self.root, "tex/a.png", "original", "本项目自制")]}

    def tearDown(self):
        self.tmp.cleanup()

    def test_pack_only_listed(self):
        out = Path(self.tmp.name) / "pack.zip"
        r = ap.pack(self.root, self.m, out)
        names = zipfile.ZipFile(out).namelist()
        self.assertEqual(sorted(names), ["PACK_MANIFEST.json", "tex/a.png"])
        self.assertEqual(r["files"], 1)
        with self.assertRaises(ap.AssetError):
            ap.pack(self.root, self.m, out)  # never overwrites

    def test_refusals_write_nothing(self):
        out = Path(self.tmp.name) / "bad.zip"
        cases = [
            dict(private=True), dict(license="unknown"), dict(origin=" "), dict(path="../x.png"),
            dict(path="C:/x.png"), dict(path="tex\\a.png"), dict(sha256="0" * 64), dict(path="tex/missing.png"),
        ]
        for change in cases:
            m = {"allowed_licenses": self.m["allowed_licenses"], "assets": [dict(self.m["assets"][0], **change)]}
            with self.assertRaises(ap.AssetError, msg=str(change)):
                ap.pack(self.root, m, out)
            self.assertFalse(out.exists())
        dup = {"allowed_licenses": ["original"], "assets": self.m["assets"] * 2}
        with self.assertRaises(ap.AssetError):
            ap.check(self.root, dup)
        with self.assertRaises(ap.AssetError):
            ap.check(self.root, {"allowed_licenses": ["original"], "assets": []})


if __name__ == "__main__":
    unittest.main()
