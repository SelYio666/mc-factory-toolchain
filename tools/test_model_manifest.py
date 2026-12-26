import json
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

import model_manifest


def _text(value=b""):
    return struct.pack("<i", len(value)) + value


def _pmx_fixture():
    data = bytearray(b"PMX ")
    data.extend(struct.pack("<fB", 2.0, 8))
    data.extend(bytes([1, 0, 1, 1, 1, 1, 1, 1]))
    data.extend(_text() * 4)
    data.extend(struct.pack("<I", 1))
    data.extend(struct.pack("<8f", 0, 0, 0, 0, 1, 0, 0, 0))
    data.extend(struct.pack("<b", 0))
    data.extend(struct.pack("<b", 0))
    data.extend(struct.pack("<f", 1.0))
    data.extend(struct.pack("<I", 1))
    data.extend(_text() * 2)
    data.extend(struct.pack("<11f", *(0.0 for _ in range(11))))
    data.extend(struct.pack("<B", 0))
    data.extend(struct.pack("<5f", *(0.0 for _ in range(5))))
    data.extend(struct.pack("<b", -1))
    data.extend(struct.pack("<b", -1))
    data.extend(struct.pack("<B", 0))
    data.extend(struct.pack("<B", 1))
    data.extend(struct.pack("<b", -1))
    data.extend(_text())
    data.extend(struct.pack("<I", 3))
    data.extend(struct.pack("<I", 0))
    data.extend(struct.pack("<I", 0))
    data.extend(struct.pack("<I", 1))
    data.extend(_text() * 2)
    data.extend(struct.pack("<3f", 0, 0, 0))
    data.extend(struct.pack("<b", -1))
    data.extend(struct.pack("<iH", 0, 0x0101))
    data.extend(struct.pack("<b", 0))
    data.extend(struct.pack("<bI f I", 0, 1, 1.0, 0))
    data.extend(struct.pack("<I", 1))
    data.extend(_text() * 2)
    data.extend(struct.pack("<bBBB", 0, 0, 0, 0))
    data.extend(struct.pack("<14fB", *(0.0 for _ in range(14)), 0))
    data.extend(struct.pack("<I", 1))
    data.extend(_text() * 2)
    data.extend(struct.pack("<Bbb", 0, 0, 0))
    data.extend(struct.pack("<24f", *(0.0 for _ in range(24))))
    return bytes(data)


def _vmd_fixture():
    header = b"Vocaloid Motion Data 0002".ljust(30, b"\0")
    rows = []
    for name, frame in (("idle", 0), ("idle", 10)):
        rows.append(name.encode("cp932").ljust(15, b"\0"))
        rows.append(struct.pack("<I", frame))
        rows.append(struct.pack("<7f", *(0.0 for _ in range(7))))
        rows.append(bytes(64))
    return header + struct.pack("<I", 2) + b"".join(rows)


class ModelManifestTests(unittest.TestCase):
    def test_build_manifest_parses_pmx_and_vmd_and_validates_schema(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "hero.pmx").write_bytes(_pmx_fixture())
            (root / "motion.vmd").write_bytes(_vmd_fixture())
            output = root / "model_manifest.json"
            manifest = model_manifest.build_manifest(root)
            output.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

            self.assertEqual(manifest["totals"]["model_files"], 1)
            self.assertEqual(manifest["totals"]["motion_files"], 1)
            self.assertEqual(manifest["totals"]["vertices"], 1)
            self.assertEqual(manifest["totals"]["materials"], 1)
            self.assertEqual(manifest["totals"]["bones"], 1)
            self.assertEqual(manifest["totals"]["ik_constraints"], 1)
            self.assertEqual(manifest["totals"]["rigid_bodies"], 1)
            self.assertEqual(manifest["totals"]["joints"], 1)
            self.assertEqual(manifest["totals"]["motion_records"], 2)
            self.assertEqual(manifest["totals"]["animation_tracks"], 1)
            self.assertRegex(manifest["content_sha256"], r"^[0-9a-f]{64}$")
            schema = json.loads(Path(__file__).parents[1].joinpath("docs/model_manifest.schema.json").read_text(encoding="utf-8"))
            Draft202012Validator(schema, format_checker=FormatChecker()).validate(manifest)

    def test_supported_pmx_morph_types_keep_following_sections_aligned(self):
        for morph_type, payload in (
            (8, struct.pack("<bB28f", 0, 0, *(0.0 for _ in range(28)))),
            (9, struct.pack("<bf", 0, 0.0)),
            (10, struct.pack("<bB6f", 0, 0, *(0.0 for _ in range(6)))),
        ):
            data = _text() + _text() + struct.pack("<BBI", 0, morph_type, 1) + payload
            reader = model_manifest._Reader(data, f"morph-{morph_type}")
            model_manifest._skip_morph(reader, 1, 1, 1)
            self.assertEqual(reader.offset, len(data))

    def test_zip_manifest_reuses_safe_source_inventory(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            archive = root / "source.zip"
            with zipfile.ZipFile(archive, "w") as zipped:
                zipped.writestr("hero.pmx", _pmx_fixture())
                zipped.writestr("motion.vmd", _vmd_fixture())
                zipped.writestr("../unsafe.txt", b"unsafe")
            manifest = model_manifest.build_manifest(archive)

        self.assertEqual(manifest["source_kind"], "zip")
        self.assertEqual(manifest["totals"]["model_files"], 1)
        self.assertEqual(manifest["totals"]["motion_files"], 1)
        self.assertEqual(manifest["audit"]["invalid_paths"], ["../unsafe.txt"])
        self.assertIn("source audit issue: invalid_paths", manifest["warnings"])

    def test_pmd_is_reported_as_unsupported_and_strict_cli_fails(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "legacy.pmd").write_bytes(b"PMD")
            output = root / "manifest.json"
            code = model_manifest.main([str(root), "--output", str(output), "--strict"])
            manifest = json.loads(output.read_text(encoding="utf-8"))

        self.assertEqual(code, 2)
        self.assertEqual(manifest["files"][0]["parse_status"], "unsupported")
        self.assertTrue(manifest["warnings"])


if __name__ == "__main__":
    unittest.main()
