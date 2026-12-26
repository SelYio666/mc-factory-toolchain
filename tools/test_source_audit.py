import json
import tempfile
import unittest
import zipfile
from pathlib import Path

import source_audit


class SourceAuditTests(unittest.TestCase):
    def test_directory_inventory_hashes_and_detects_missing_texture(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "models").mkdir()
            (root / "textures").mkdir()
            (root / "models" / "hero.pmx").write_bytes(
                b"PMX \x00 textures/hero.png textures/missing.png"
            )
            (root / "textures" / "hero.png").write_bytes(b"hero")
            (root / "a").mkdir(); (root / "b").mkdir()
            (root / "a" / "readme.txt").write_text("a", encoding="utf-8")
            (root / "b" / "readme.txt").write_text("b", encoding="utf-8")
            result = source_audit.audit(root)
        self.assertEqual(result["source_kind"], "directory")
        self.assertEqual(len(result["entries"]), 4)
        self.assertEqual(result["missing_textures"], ["textures/missing.png"])
        self.assertEqual(result["duplicate_names"][0]["name"], "readme.txt")
        self.assertEqual(len(result["source_sha256"]), 64)

    def test_zip_inventory_preserves_duplicate_member_and_rejects_unsafe_path(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "source.zip"
            with zipfile.ZipFile(path, "w") as z:
                z.writestr("textures/a.png", b"one")
                z.writestr("textures/a.png", b"two")
                z.writestr("../unsafe.txt", b"bad")
            result = source_audit.audit(path)
        self.assertEqual(result["source_kind"], "zip")
        self.assertEqual(result["duplicate_paths"], ["textures/a.png"])
        self.assertEqual(result["invalid_paths"], ["../unsafe.txt"])
        self.assertEqual(len(result["entries"]), 2)

    def test_strict_cli_fails_when_audit_has_issues(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "model.pmx").write_bytes(b"PMX textures/nope.png")
            output = root / "manifest.json"
            code = source_audit.main([str(root), "--strict", "--output", str(output)])
            self.assertEqual(code, 2)
            report = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(report["missing_textures"], ["textures/nope.png"])


if __name__ == "__main__":
    unittest.main()
