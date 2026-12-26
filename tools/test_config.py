import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import config


class ConfigTests(unittest.TestCase):
    def test_defaults_stay_inside_checkout(self):
        with patch.dict(os.environ, {}, clear=True):
            paths = config.load_paths()
        for path in (paths.mod, paths.workshop, paths.foreman, paths.mod_src, paths.flipbooks):
            self.assertTrue(str(path).startswith(str(config.REPO_ROOT)))
        self.assertNotIn("MC-Workshop", str(paths.workshop))
        self.assertNotIn("新建文件夹", str(paths.foreman))

    def test_environment_paths_are_resolved(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            values = {
                "FACTORY_MOD": str(root / "mod"),
                "FACTORY_WORKSHOP": str(root / "workshop"),
                "FACTORY_FOREMAN": str(root / "foreman"),
                "FACTORY_MOD_SRC": str(root / "EnemyCatalog.java"),
                "FACTORY_FLIPBOOKS": str(root / "flipbooks.zip"),
            }
            with patch.dict(os.environ, values, clear=True):
                paths = config.load_paths()
        self.assertEqual(paths.mod, root / "mod")
        self.assertEqual(paths.workshop, root / "workshop")
        self.assertEqual(paths.foreman, root / "foreman")
        self.assertEqual(paths.mod_src, root / "EnemyCatalog.java")
        self.assertEqual(paths.flipbooks, root / "flipbooks.zip")

    def test_require_file_gives_setting_name(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaisesRegex(FileNotFoundError, "FACTORY_MOD_SRC.*java-check"):
                config.require_file(Path(td) / "missing.java", "FACTORY_MOD_SRC", "java-check")


if __name__ == "__main__":
    unittest.main()
