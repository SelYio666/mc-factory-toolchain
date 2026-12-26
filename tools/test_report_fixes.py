"""Regression tests for the issues in MC-Factory-Toolkit-v13-测试报告.md (BUG-1 .. BUG-6)."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import ai_review
import batch_templates as bt
import chapter_dryrun
import wave_runner


def run(fn, argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = fn(argv)
    return code, json.loads(buf.getvalue())


class ReportFixes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        self.runs = str(self.d / "runs")

    def tearDown(self):
        self.tmp.cleanup()

    def test_bug1_out_is_a_batch_folder(self):
        code, out = run(bt.main, ["t1", "沙漠神殿", str(self.d / "t1"), "--balance", "none"])
        self.assertEqual(code, 0)
        self.assertTrue((self.d / "t1" / "plan.json").is_file())
        code, st = run(wave_runner.main, [str(self.d / "t1"), "--runs", self.runs, "status"])
        self.assertEqual(code, 0)
        # a .json path still works as before
        code, _ = run(bt.main, ["t2", "x", str(self.d / "b2" / "plan.json"), "--balance", "none"])
        self.assertEqual(code, 0)
        self.assertTrue((self.d / "b2" / "plan.json").is_file())

    def test_bug4_missing_or_empty_plan_is_a_clear_error(self):
        code, out = run(wave_runner.main, [str(self.d / "nope"), "--runs", self.runs, "status"])
        self.assertEqual(code, 2)
        self.assertIn("no plan.json", out["error"])
        (self.d / "empty").mkdir()
        (self.d / "empty" / "plan.json").write_text("", encoding="utf-8")
        code, out = run(wave_runner.main, [str(self.d / "empty"), "--runs", self.runs, "status"])
        self.assertEqual(code, 2)
        self.assertIn("bad plan.json", out["error"])
        code, out = run(chapter_dryrun.main, [str(self.d / "nope")])
        self.assertEqual(code, 2)
        self.assertIn("factory_chapter", out["error"])

    def test_bug5_status_before_approve_lists_plan(self):
        run(bt.main, ["t1", "沙漠神殿", str(self.d / "t1"), "--balance", "none"])
        code, st = run(wave_runner.main, [str(self.d / "t1"), "--runs", self.runs, "status"])
        self.assertFalse(st["approved"])
        self.assertEqual(len(st["plan_tickets"]), 5)
        code, pv = run(wave_runner.main, [str(self.d / "t1"), "--runs", self.runs, "preview", "--prompts"])
        self.assertEqual(len(pv["prompts"]), 5)
        self.assertIn("沙漠神殿", pv["prompts"]["t1.enemy"])

    def test_bug6_verdict_parser(self):
        ok = '说明\n{"verdict":"accept","score":8,"problems":["字段 {hp} 的说明不清楚"],"notes":"可用"}'
        self.assertEqual(ai_review.parse_verdict(ok)["verdict"], "accept")
        for bad in ('{"verdict":"accept","score":99,"problems":[]}',
                    '{"verdict":"accept","problems":[]}',
                    '{"verdict":"accept","score":8,"problems":"x"}',
                    '{"verdict":"maybe","score":8,"problems":[]}'):
            self.assertIsNone(ai_review.parse_verdict(bad), bad)
        two = '{"verdict":"reject","score":3,"problems":[]}\n{"verdict":"accept","score":7,"problems":[]}'
        self.assertEqual(ai_review.parse_verdict(two)["verdict"], "accept")  # last one wins

    # ---- v13.1 retest report (NB-1 .. NB-5) ----
    def test_nb1_html_status_shows_plan_and_bad_target(self):
        run(bt.main, ["t1", "沙漠神殿", str(self.d / "t1"), "--balance", "none"])
        page = self.d / "new" / "dir" / "s.html"
        code, out = run(wave_runner.main, [str(self.d / "t1"), "--runs", self.runs, "status", "--html", str(page)])
        self.assertEqual(code, 0)
        self.assertEqual(len(out["plan_tickets"]), 5)
        html = page.read_text(encoding="utf-8")
        self.assertIn("t1.enemy", html)
        self.assertIn("not-approved", html)
        bad = self.d / "t1" / "plan.json" / "x.html"  # parent is a file
        code, out = run(wave_runner.main, [str(self.d / "t1"), "--runs", self.runs, "status", "--html", str(bad)])
        self.assertEqual(code, 2)
        self.assertIn("error", out)

    def test_nb2_other_clis_missing_batch(self):
        import autopilot
        code, out = run(ai_review.main, [str(self.d / "nope"), "prompt", "t1.enemy"])
        self.assertEqual(code, 2)
        self.assertIn("no plan.json", out["error"])
        code, out = run(autopilot.main, [str(self.d / "nope"), "--owner", "x"])
        self.assertEqual(code, 2)
        self.assertIn("no plan.json", out["error"])

    def test_nb3_missing_default_scale_fails_closed(self):
        import checks
        old_derive, old_cache = checks.sc.derive, checks._DEFAULT_SCALE

        def boom(*a, **k):
            raise FileNotFoundError("gone")
        try:
            checks.sc.derive, checks._DEFAULT_SCALE = boom, None
            r = checks.run_check("enemy", '[{"id": "x", "hp": 9999}]')
            self.assertFalse(r["ok"])
            self.assertFalse(r["range_checked"])
            self.assertIn("default game ranges unavailable", r["errors"][0])
            self.assertIsNone(checks._DEFAULT_SCALE)  # failure is not cached
        finally:
            checks.sc.derive, checks._DEFAULT_SCALE = old_derive, old_cache

    def test_nb4_bad_balance_json(self):
        bad = self.d / "bad.json"
        bad.write_text("{not valid json", encoding="utf-8")
        code, out = run(bt.main, ["t9", "x", str(self.d / "o"), "--balance", str(bad)])
        self.assertEqual(code, 2)
        self.assertIn("not a valid balance.json", out["error"])
        self.assertFalse((self.d / "o").exists())

    def test_nb5_verdict_required_fields(self):
        for bad in ('{"verdict":"accept","score":8,"notes":"x"}',            # no problems
                    '{"verdict":"accept","score":8,"problems":[],"notes":{"x":1}}'):  # notes not a string
            self.assertIsNone(ai_review.parse_verdict(bad), bad)
        self.assertIsNotNone(ai_review.parse_verdict('{"verdict":"accept","score":8,"problems":[]}'))  # notes optional


if __name__ == "__main__":
    unittest.main()
