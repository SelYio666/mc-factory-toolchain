import tempfile
import unittest
from pathlib import Path

import neoforge_template


class NeoForgeTemplateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_create_generates_moddevgradle_project_and_gametest_entry(self):
        output = self.root / "sunmint"

        result = neoforge_template.create_project(
            output,
            mod_id="sunmint",
            mod_name="Sun Mint",
            group_id="local.sunmint",
            mod_version="0.1.0",
            mod_license="MIT",
        )

        self.assertEqual(result["mod_id"], "sunmint")
        self.assertEqual(result["files"], 9)
        self.assertTrue((output / "settings.gradle").is_file())
        self.assertTrue((output / "build.gradle").is_file())
        self.assertTrue((output / "gradle.properties").is_file())
        self.assertTrue((output / "src/main/java/local/sunmint/SunmintMod.java").is_file())
        self.assertTrue((output / "src/main/java/local/sunmint/SunmintGameTests.java").is_file())
        self.assertTrue((output / "src/main/templates/META-INF/neoforge.mods.toml").is_file())
        build = (output / "build.gradle").read_text(encoding="utf-8")
        self.assertIn("id 'net.neoforged.moddev' version '2.0.151'", build)
        self.assertIn('gameTestServer {', build)
        props = (output / "gradle.properties").read_text(encoding="utf-8")
        self.assertIn("neo_version=21.1.268", props)
        toml = (output / "src/main/templates/META-INF/neoforge.mods.toml").read_text(encoding="utf-8")
        self.assertIn('modId="${mod_id}"', toml)
        game_test = (output / "src/main/java/local/sunmint/SunmintGameTests.java").read_text(encoding="utf-8")
        self.assertIn('@GameTest(template = "empty")', game_test)

    def test_create_rejects_invalid_identifiers_and_existing_output(self):
        with self.assertRaisesRegex(neoforge_template.TemplateError, "mod_id"):
            neoforge_template.create_project(self.root / "bad", mod_id="Bad-ID", mod_name="Bad")
        with self.assertRaisesRegex(neoforge_template.TemplateError, "group_id"):
            neoforge_template.create_project(self.root / "bad", mod_id="good_id", mod_name="Good", group_id="bad")
        with self.assertRaisesRegex(neoforge_template.TemplateError, "mod_name"):
            neoforge_template.create_project(self.root / "bad-name", mod_id="good_id", mod_name='Bad "Name"')

        output = self.root / "existing"
        output.mkdir()
        with self.assertRaisesRegex(neoforge_template.TemplateError, "already exists"):
            neoforge_template.create_project(output, mod_id="good_id", mod_name="Good")

    def test_main_writes_machine_readable_summary(self):
        output = self.root / "arc"
        code = neoforge_template.main([
            str(output),
            "--mod-id", "arc",
            "--mod-name", "Arc Mod",
            "--group-id", "com.example.arc",
            "--version", "1.2.3",
        ])
        self.assertEqual(code, 0)
        self.assertIn("arc", (output / "gradle.properties").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
