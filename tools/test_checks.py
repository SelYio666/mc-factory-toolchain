"""Checks run against MC-Factory's real validators. Pipeline tests use the fake Foreman from test_wave_runner."""
import copy
import json
import unittest

import batch_templates as bt
import checks
import toolchain_plan as tp
from test_wave_runner import PLAN, Base


def atk(i="a1", **kw):
    return {"id": i, "range": 2.5, "telegraphTicks": 8, "hitTick": 10, "durationTicks": 20,
            "damageMul": 1.0, "cooldownTicks": 20, **kw}


def enemy(i="frost_grunt", **kw):
    return {"id": i, "displayName": "霜兵", "archetype": "melee", "hp": 40, "atk": 6, "def": 1, "speed": 0.3,
            "shield": 0, "reach": 2.5, "aggroRange": 12, "leashRange": 24, "telegraphTicks": 8,
            "multiplayerTargetSwitch": False, "behaviors": ["patrol", "chase", "melee_attack"],
            "attacks": [atk()], "drops": [{"item": "minecraft:ice", "count": 1, "chance": 0.5, "dedupKey": "d1"}], **kw}


BOSS = {"id": "frost_king", "displayName": "霜王", "archetype": "boss_2phase", "hp": 800, "atk": 12, "def": 4,
        "shield": 100, "summonLimit": 2, "enrageSeconds": 300,
        "phases": [{"phase": 1, "hpThreshold": 1.0, "triggerOnce": True, "attacks": [atk()], "summonIds": []},
                   {"phase": 2, "hpThreshold": 0.5, "triggerOnce": True, "attacks": [atk("a2")],
                    "summonIds": ["frost_grunt"]}],
        "multiplayer": {"hpScalePerExtraPlayer": 0.5, "shieldBreakAtomic": True, "dedupPhaseTransition": True,
                        "dedupSummons": True, "dedupDamagePerTick": True, "cleanupSummonsOnDeath": True},
        "drops": [{"item": "minecraft:diamond", "count": 1, "chance": 1.0, "dedupKey": "k1"}]}

CHAPTER = {"id": "ch_frost", "title": "冰原", "template": "boss_challenge", "startNode": "s", "replayable": True,
           "multiplayer": {"sharedProgress": True, "perPlayerRewards": True, "rejoinSafe": True},
           "checkpoints": ["w"],
           "nodes": [{"id": "s", "kind": "start", "title": "出发", "next": ["w"]},
                     {"id": "w", "kind": "wave", "title": "清怪", "next": ["b"], "enemyIds": ["frost_grunt"]},
                     {"id": "b", "kind": "boss", "title": "霜王", "next": ["c"], "enemyIds": ["frost_king"]},
                     {"id": "c", "kind": "complete", "title": "完成", "next": [], "rewardId": "r1"}],
           "rewards": [{"id": "r1", "claimKey": "ch_frost_r1", "items": ["minecraft:diamond"]}]}

VFX = {"id": "frost_slash", "preset": "frost", "color": "#88CCFF", "scale": 1.0, "speed": 1.0, "durationTicks": 10,
       "particleCount": 40, "alpha": 0.8, "trailLength": 2.0, "bone": "weapon_tip", "triggerTick": 6, "seed": 1,
       "qualityTier": "mid", "telegraphCritical": False, "damageCoupled": False}

CHARACTER = {
    "id": "frost_knight",
    "displayName": "霜骑士",
    "heightMeters": 1.8,
    "bodyProportions": {"torsoHeight": 12, "armLength": 10, "legLength": 14, "shoulderWidth": 8},
    "headScale": 1.0,
    "skeletonTemplate": "mc_humanoid_v1",
    "weaponType": "sword_1h",
    "dominantHand": "right",
    "handGrip": {"offset": [0, 0, 0], "rotation": [0, 0, 0]},
    "textureResolution": 64,
    "animations": ["idle"],
    "skills": ["frost_slash_skill"],
    "stats": {"hp": 120, "atk": 12, "def": 4, "spMax": 100, "moveSpeed": 0.25},
    "effects": [],
    "audio": [],
    "license": {"source": "original test fixture", "status": "original"},
}

WEAPON = {
    "id": "frost_saber",
    "displayName": "霜刃",
    "template": "sword_1h",
    "length": 8,
    "gripOffset": [0, 0, 0],
    "tipOffset": [0, 0, 8],
    "twoHanded": False,
    "damageMul": 1.0,
    "shieldMul": 1.0,
    "reach": 3.0,
    "license": {"source": "original test fixture", "status": "original"},
}

SKILL = {
    "id": "frost_slash_skill",
    "displayName": "霜刃斩",
    "type": "normal",
    "input": "left_click",
    "windupTicks": 3,
    "activeTicks": 4,
    "recoveryTicks": 5,
    "cancelWindow": [3, 8],
    "range": 3.0,
    "damageMul": 1.2,
    "element": "ice",
    "shieldBreak": 1.0,
    "spDelta": 0,
    "cooldownTicks": 10,
    "invulnTicks": 0,
    "armorMul": 1.0,
    "components": ["melee_slash"],
    "hits": [{"key": "slash", "tick": 4, "mul": 1.2, "shield": 1.0, "sp": 0, "stagger": 5}],
}

ANIMATION = {
    "sourceCharacter": "frost_knight",
    "targetCharacter": "frost_knight",
    "weaponTemplate": "sword_1h",
    "clipsAnalyzed": 1,
    "anomalies": [],
    "summary": {"info": 0, "warn": 0, "error": 0, "passed": True, "cacheHit": False},
}


def fence(x):
    return "说明文字\n```json\n" + json.dumps(x, ensure_ascii=False) + "\n```\n"


class Checks(unittest.TestCase):
    def test_good_answers_pass(self):
        # these fixtures use the old factory numbers (hp 40), so the game range check is off: scale={}
        self.assertTrue(checks.run_check("enemy", fence([enemy(), enemy("ice_archer", archetype="ranged")]), {}, {})["ok"])
        self.assertTrue(checks.run_check("boss", fence(BOSS), {"enemy": ["frost_grunt"]}, {})["ok"])
        self.assertTrue(checks.run_check("chapter", fence(CHAPTER), {"enemy": ["frost_grunt"], "boss": ["frost_king"]})["ok"])
        self.assertTrue(checks.run_check("vfx", json.dumps([VFX]))["ok"])

    def test_extended_schema_checks_pass(self):
        for kind, data in (("character", CHARACTER), ("weapon", WEAPON), ("skill", SKILL), ("animation", ANIMATION)):
            result = checks.run_check(kind, fence(data), {}, {})
            self.assertTrue(result["ok"], (kind, result["errors"]))
            self.assertEqual(result["items"], 1)

    def test_extended_schema_checks_fail_with_schema_reason(self):
        cases = [
            ("character", {**CHARACTER, "heightMeters": 0.2}, "character"),
            ("weapon", {**WEAPON, "length": 0}, "weapon"),
            ("skill", {**SKILL, "components": []}, "skill"),
            ("animation", {**ANIMATION, "summary": {**ANIMATION["summary"], "error": -1}}, "animation_report"),
        ]
        for kind, data, schema_name in cases:
            result = checks.run_check(kind, fence(data), {}, {})
            self.assertFalse(result["ok"], kind)
            self.assertIn(f"[{schema_name}]", " ".join(result["errors"]))

    def test_extended_check_tags_are_recognized(self):
        self.assertEqual(
            {checks.tag_of(f"[check:{kind}] task") for kind in ("character", "weapon", "skill", "animation")},
            {"character", "weapon", "skill", "animation"},
        )

    def test_default_scale_is_on(self):
        # two-argument call must still catch out-of-range numbers (report BUG-2)
        r = checks.run_check("enemy", fence([enemy()]))
        self.assertFalse(r["ok"])
        self.assertIn("range", " ".join(r["errors"]))

    def test_non_string_id_does_not_raise(self):
        # report BUG-3: id=[] used to raise TypeError
        for bad in ([], {}, 3):
            r = checks.run_check("enemy", fence([enemy(id=bad), enemy()]), {}, {})
            self.assertFalse(r["ok"])
            self.assertIn("id must be a string", " ".join(r["errors"]))

    def test_bad_answers_fail_with_reasons(self):
        cases = [
            ("enemy", fence([enemy(), enemy()]), {}, "duplicate ids"),
            ("enemy", fence([enemy(attacks=[atk(), atk()])]), {}, "duplicate attack"),
            ("enemy", fence([enemy(leashRange=5)]), {}, "leashRange"),
            ("enemy", fence([enemy(speed=9)]), {}, "speed"),
            ("enemy", "我不会写", {}, "no JSON"),
            ("boss", fence(BOSS), {"enemy": ["other"]}, "unknown enemies"),
            ("chapter", fence(CHAPTER), {"enemy": ["x"], "boss": ["frost_king"]}, "unknown enemies"),
            ("vfx", fence([dict(VFX, damageCoupled=True)]), {}, "damageCoupled"),
            ("enemy", fence([enemy()]), {"enemy": ["frost_grunt"]}, "already used"),
        ]
        for kind, text, known, word in cases:
            r = checks.run_check(kind, text, known, {})
            self.assertFalse(r["ok"], word)
            self.assertIn(word, " ".join(r["errors"]), word)

    def test_broken_chapter_graph(self):
        bad = copy.deepcopy(CHAPTER); bad["nodes"][1]["next"] = []
        self.assertFalse(checks.run_check("chapter", fence(bad))["ok"])

    def test_template_plan(self):
        plan = bt.content_pack("frost", "冰原")
        self.assertEqual([p["id"] for p in plan][-1], "frost.signoff")
        self.assertTrue(all(len(p["summary"]) <= tp.MAX_SUMMARY for p in plan))
        self.assertEqual({checks.tag_of(p["summary"]) for p in plan}, {"enemy", "vfx", "boss", "chapter", None})
        for bad in (("Bad", "x"), ("ok", ""), ("ok", "x" * 41)):
            with self.assertRaises(tp.PlanError):
                bt.content_pack(*bad)
        with self.assertRaises(tp.PlanError):
            bt.content_pack("ok", "x", routes={"boss": "human"})


TAGGED = [{"id": "E", "deps": [], "route": "kiro", "summary": "[check:enemy] 写敌人"},
          {"id": "B", "deps": ["E"], "route": "kiro", "summary": "[check:boss] 写首领"}]


class Pipeline(Base):
    def setUp(self):
        global PLAN
        super().setUp()
        self.w.close()
        (self.batch / "plan.json").write_text(json.dumps(TAGGED, ensure_ascii=False), encoding="utf-8")
        self.w = self.make()
        self.approve()

    def test_failed_check_then_repair_hint(self):
        self.w.send()
        self.fake.finish(self.job("E"), out=fence([enemy(leashRange=5)]))
        r = self.w.collect()
        self.assertIn("auto check", r["failed"][0]["reason"])
        self.assertTrue((self.batch / "outputs" / "E-a1.check.json").is_file())
        self.w.retry("E", "owner"); self.w.send()
        sent = (self.runs / self.job("E") / "prompt.txt").read_bytes().decode()
        self.assertIn("没有通过自动检查", sent); self.assertIn("leashRange", sent)
        self.fake.finish(self.job("E"), out=fence([enemy()]))
        self.assertEqual(self.w.collect()["review"][0]["ticket"], "E")  # repaired prompt still matches its record

    def test_boss_checked_against_accepted_enemies(self):
        self.w.send()
        self.fake.finish(self.job("E"), out=fence([enemy("snow_wolf")])); self.w.collect()
        self.w.review("E", "owner", True); self.w.send()
        self.fake.finish(self.job("B"), out=fence(BOSS))  # summons frost_grunt, which upstream never made
        self.assertIn("unknown enemies", " ".join(self.w.collect()["failed"][0]["errors"]))


if __name__ == "__main__":
    unittest.main()
