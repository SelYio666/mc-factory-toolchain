from pathlib import Path
import json
import unittest

import asset_pack
import export_pack
import produce
import toolchain_plan as tp
from test_checks import VFX, fence
from test_export import PLAN, game_enemy
from test_wave_runner import Base


class ExportAssetGate(Base):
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

    def _manifest(self, private=False, license_name="MIT"):
        root = Path(self.tmp.name) / "assets-root"
        root.mkdir()
        item = root / "textures" / "hero.png"
        item.parent.mkdir()
        item.write_bytes(b"hero")
        manifest = root / "assets_manifest.json"
        manifest.write_text(json.dumps({
            "allowed_licenses": ["MIT"],
            "assets": [asset_pack.add_entry(root, "textures/hero.png", license_name, "test") | {"private": private}],
        }), encoding="utf-8")
        return root, manifest

    def test_private_asset_is_rejected_before_export_directory_is_created(self):
        root, manifest = self._manifest(private=True)
        with self.assertRaises(asset_pack.AssetError):
            export_pack.export(self.batch, self.out, asset_root=root, asset_manifest=manifest)
        self.assertFalse(self.out.exists())

    def test_unknown_license_is_rejected_before_export_directory_is_created(self):
        root, manifest = self._manifest(license_name="Unknown-License")
        with self.assertRaises(asset_pack.AssetError):
            export_pack.export(self.batch, self.out, asset_root=root, asset_manifest=manifest)
        self.assertFalse(self.out.exists())

    def test_only_one_asset_gate_path_is_rejected(self):
        root, _ = self._manifest()
        with self.assertRaises(asset_pack.AssetError):
            export_pack.export(self.batch, self.out, asset_root=root)


    def test_source_audit_blocks_missing_texture_before_export(self):
        source = Path(self.tmp.name) / "source"
        source.mkdir()
        (source / "hero.pmx").write_bytes(b"PMX textures/missing.png")
        self.w.review("E", "owner", True)
        self.w.review("V", "owner", True)
        with self.assertRaisesRegex(tp.StateError, "source audit failed"):
            export_pack.export(self.batch, self.out, source_audit_path=source)
        self.assertFalse(self.out.exists())

    def test_valid_manifest_is_recorded_in_export_report(self):
        root, manifest = self._manifest()
        self.w.review("E", "owner", True)
        self.w.review("V", "owner", True)
        report = export_pack.export(self.batch, self.out, asset_root=root, asset_manifest=manifest)
        self.assertEqual(report["assets"]["files"][0]["path"], "textures/hero.png")
        self.assertTrue(len(report["assets"]["manifest_sha256"]) == 64)


class ProduceApproval(Base):
    def test_plan_requires_explicit_approval(self):
        self.w.close()
        self.assertFalse(produce.ensure_plan_approval(self.batch, self.runs, "owner", approve=False))
        w = produce.WaveRunner(self.batch, self.runs, None)
        try:
            self.assertFalse(w.status()["approved"])
        finally:
            w.close()
        self.assertTrue(produce.ensure_plan_approval(self.batch, self.runs, "owner", approve=True))
        w = produce.WaveRunner(self.batch, self.runs, None)
        try:
            self.assertTrue(w.status()["approved"])
        finally:
            w.close()


if __name__ == "__main__":
    unittest.main()
