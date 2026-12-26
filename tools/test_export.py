"""Scale tag, exporter and the game's own loader. Uses the fake Foreman; no model is called."""
import json
import tempfile
import unittest
from pathlib import Path

import batch_templates as bt
import checks
import export_pack as ex
import scale as sc
import toolchain_plan as tp
from test_checks import BOSS, VFX, enemy, fence
from test_wave_runner import Base

GAME = sc.derive()


def game_enemy(i, **kw):
    return enemy(i, hp=400, atk=80, **{"def": 30}, **kw)


class Scale(unittest.TestCase):
    def test_tag_round_trip_and_template(self):
        t = sc.tag(GAME, ["normal", "elite"])
        self.assertEqual(sc.parse("[check:enemy]" + t + " 文字")["normal"]["hp"], GAME["normal"]["hp"])
        plan = bt.content_pack("frost", "冰原", scale=GAME)
        self.assertTrue(all(len(p["summary"]) <= tp.MAX_SUMMARY for p in plan))
        self.assertEqual(checks.tag_of(plan[0]["summary"]), "enemy")
        self.assertIn("320-480", plan[0]["summary"])

    def test_tiny_numbers_fail(self):
        r = checks.run_check("enemy", fence([enemy()]), {}, GAME)  # hp 40: the old factory scale
        self.assertFalse(r["ok"])
        self.assertIn("hp=40", " ".join(r["errors"]))
        self.assertTrue(checks.run_check("enemy", fence([game_enemy("ice_ok")]), {}, GAME)["ok"])


PLAN = [{"id": "E", "deps": [], "route": "kiro", "summary": "[check:enemy] 敌人"},
        {"id": "V", "deps": [], "route": "kiro", "summary": "[check:vfx] 特效"},
        {"id": "B", "deps": ["E"], "route": "kiro", "summary": "[check:boss] 首领"}]


class Export(Base):
    def setUp(self):
        super().setUp()
        self.w.close()
        (self.batch / "plan.json").write_text(json.dumps(PLAN, ensure_ascii=False), encoding="utf-8")
        self.w = self.make()
        self.approve()
        self.w.send()
        self.fake.finish(self.job("E"), out=fence([game_enemy("ice_a"), game_enemy("frost_grunt")]))
        self.fake.finish(self.job("V"), out=fence([VFX]))
        self.w.collect()
        self.out = Path(self.tmp.name) / "export"

    def test_needs_acceptance_unless_preview(self):
        with self.assertRaises(tp.StateError):
            ex.export(self.batch, self.out)
        with self.assertRaises(ValueError):
            ex.export(self.batch, self.out, preview=True)  # preview folder must say so
        rep = ex.export(self.batch, Path(self.tmp.name) / "x-preview", preview=True)
        self.assertEqual(sorted(rep["added_enemies"]), ["frost_grunt", "ice_a"])

    def test_accepted_export_and_game_loader(self):
        self.w.review("E", "owner", True); self.w.review("V", "owner", True)
        self.w.send(); self.fake.finish(self.job("B"), out=fence(BOSS)); self.w.collect()
        self.w.review("B", "owner", True)
        rep = ex.export(self.batch, self.out, element="frost")
        self.assertEqual(sorted(rep["added_enemies"]), ["frost_grunt", "frost_king", "ice_a"])
        self.assertEqual(rep["vfx"], ["frost_slash"])
        self.assertTrue(any("frost_king" in v for v in rep["out_of_range"]))  # hp 800 vs game bosses 30700+
        bal = json.loads((self.out / "assets" / "mc_cast" / "balance.json").read_text(encoding="utf-8"))
        self.assertEqual(bal["enemies"]["frost_king"]["type"], "boss")
        self.assertEqual(len(bal["enemies"]["frost_king"]["pattern"]), 2)
        self.assertIn("chaser", bal["enemies"])  # original roster kept
        with self.assertRaises(FileExistsError):
            ex.export(self.batch, self.out)
        if not (ex.WORKSHOP / "jdk21" / "bin" / "javac.exe").is_file():
            self.skipTest("no JDK 21 at MC-Workshop/jdk21; game-loader probe skipped")
        out = ex.java_probe(self.out, Path(self.tmp.name) / "java")
        self.assertIn("OK frost_king tier=BOSS", out)
        self.assertIn("TOTAL 15", out)

    def test_changed_answer_blocks_export(self):
        self.w.review("E", "owner", True)
        (self.batch / "outputs" / "E-a1.txt").write_text(fence([game_enemy("evil")]), encoding="utf-8")
        rep_err = None
        try:
            ex.export(self.batch, self.out)
        except tp.StateError as e:
            rep_err = e
        # E is skipped as tampered; V not accepted; so nothing to export
        self.assertIsNotNone(rep_err)
        self.assertFalse(self.out.exists())

    def test_id_clash_with_game(self):
        bad = Path(self.tmp.name) / "clash"
        (self.batch / "outputs" / "E-a1.txt").write_text(fence([game_enemy("chaser")]), encoding="utf-8")
        with self.assertRaises(tp.StateError):
            ex.export(self.batch, Path(str(bad) + "-preview"), preview=True)


if __name__ == "__main__":
    unittest.main()
