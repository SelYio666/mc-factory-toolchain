"""Turn accepted batch answers into files the mod reads, in an isolated folder. Never edits the real mod.

Output folder (a classpath root):
  assets/mc_cast/balance.json   copy of the game's balance.json with the new enemies/boss added
  assets/mc_cast/vfx_pack.json  compiled VFX budgets, read by the mod's FactoryVfx
  EXPORT_REPORT.json            what was added, source answer hashes, numbers outside the game's ranges

Only answers with a valid acceptance record are used. `--preview` drops that rule for a look,
and then the folder name must end with `-preview` so it cannot be mistaken for a release.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import asset_pack  # noqa: E402
import checks  # noqa: E402
import source_audit  # noqa: E402
import config  # noqa: E402
import foreman_io as fio  # noqa: E402
import scale as sc  # noqa: E402
import toolchain_plan as tp  # noqa: E402
from wave_runner import WaveRunner  # noqa: E402

ELEMENTS = ("neutral", "frost", "fire", "volt")


def _answer(w: WaveRunner, tid: str, preview: bool) -> tuple[str, str]:
    row = w._rows()[tid]
    if preview:
        if row["state"] not in (tp.REVIEW, tp.ACCEPTED):
            raise tp.StateError(f"{tid} has no answer to preview (state {row['state']})")
        f = w.base / "outputs" / f"{tid}-a{row['attempt']}.txt"
    else:
        w.check_accepted(tid)
        rec = json.loads((w.base / "state" / "accepted" / f"{tid}.json").read_text(encoding="utf-8"))
        f = w.base / "outputs" / f"{tid}-a{rec['attempt']}.txt"
    data = f.read_bytes()
    return data.decode("utf-8"), fio.sha256(data)


def enemy_entry(x: dict, element: str, boss: bool = False) -> dict:
    attacks = [a for p in x["phases"] for a in p["attacks"]] if boss else x["attacks"]
    cycle = [a["durationTicks"] + a["cooldownTicks"] for a in attacks]
    return {
        "name": x["displayName"],
        "type": "boss" if boss else ("elite" if x.get("archetype") == "elite" else "normal"),
        "element": element,
        "hp": x["hp"], "def": x["def"], "res": 0, "shield": x["shield"], "power": x["atk"],
        "interval": round(sum(cycle) / len(cycle)),
        "pattern": [{"name": a["id"], "tell": a["telegraphTicks"], "mul": a["damageMul"],
                     "stagger": 2 if a["damageMul"] >= 1.4 else 1} for a in attacks],
        # read only by FactoryBrain.java; EnemyCatalog ignores unknown keys
        "factory": {"reach": x.get("reach", 3.0), "archetype": x.get("archetype", "melee"), "ranges": [a["range"] for a in attacks],
                    "hitTick": [a["hitTick"] for a in attacks], **(_phases(x) if boss else {})},
    }


def _phases(x: dict) -> dict:
    """Boss phase table over the flattened attack list: [from, to) index range per phase."""
    out, i = [], 0
    for p in x["phases"]:
        n = len(p["attacks"])
        out.append({"phase": p["phase"], "threshold": p["hpThreshold"], "from": i, "to": i + n,
                    "summons": p.get("summonIds", [])})
        i += n
    return {"phases": out, "summonLimit": x.get("summonLimit", 0)}


def export(batch, out: Path, base_balance: Path = sc.DEFAULT_BALANCE, element: str = "neutral",
           preview: bool = False, flipbooks: dict | None = None, *,
           asset_root: Path | None = None, asset_manifest: Path | None = None,
           source_audit_path: Path | None = None) -> dict:
    """flipbooks: preset -> TsubuNova flipbook name; mapped VFX also get a flipbook particle.
    batch: one batch folder or a list of them; enemies and VFX from all of them go into one pack."""
    # "dir::fire" gives one batch its own element; a plain dir uses `element`
    pairs = []
    for b in (batch if isinstance(batch, (list, tuple)) else [batch]):
        p, _, el = str(b).partition("::")
        pairs.append((Path(p), el or element))
    batches = [p for p, _ in pairs]
    for _, el in pairs:
        if el not in ELEMENTS:
            raise ValueError(f"element must be one of {ELEMENTS}")
    out = Path(out)
    if preview and not out.name.endswith("-preview"):
        raise ValueError("a preview export folder must end with -preview")
    if out.exists():
        raise FileExistsError(f"{out} exists; exports never overwrite")
    base_bytes = Path(base_balance).read_bytes()
    bal = json.loads(base_bytes.decode("utf-8-sig"))
    game_scale = sc.derive(Path(base_balance))
    if (asset_root is None) != (asset_manifest is None):
        raise asset_pack.AssetError("asset_root and asset_manifest must be supplied together")
    asset_report = None
    source_report = None
    if source_audit_path is not None:
        audited = source_audit.audit(Path(source_audit_path))
        issues = (audited["invalid_paths"] or audited["duplicate_paths"] or
                  audited["duplicate_names"] or audited["missing_textures"])
        if issues:
            raise tp.StateError(
                "source audit failed: " + json.dumps({
                    "invalid_paths": audited["invalid_paths"],
                    "duplicate_paths": audited["duplicate_paths"],
                    "duplicate_names": audited["duplicate_names"],
                    "missing_textures": audited["missing_textures"],
                }, ensure_ascii=False)
            )
        source_report = {
            "source": audited["source"],
            "source_kind": audited["source_kind"],
            "source_sha256": audited["source_sha256"],
            "entries": len(audited["entries"]),
        }
    if asset_root is not None:
        manifest_path = Path(asset_manifest)
        manifest_bytes = manifest_path.read_bytes()
        manifest = json.loads(manifest_bytes.decode("utf-8-sig"))
        items = asset_pack.check(Path(asset_root), manifest)
        asset_report = {
            "root": str(Path(asset_root).resolve()),
            "manifest": str(manifest_path.resolve()),
            "manifest_sha256": fio.sha256(manifest_bytes),
            "files": [{k: v for k, v in item.items() if k != "file"} for item in items],
        }
    report = {"batches": [str(b) for b in batches], "plan_fingerprints": {}, "preview": preview,
              "base_balance_sha256": fio.sha256(base_bytes), "added_enemies": [], "vfx": [],
              "sources": {}, "out_of_range": [], "skipped": []}
    if source_report is not None:
        report["source_audit"] = source_report
    if asset_report is not None:
        report["assets"] = asset_report
    vfx_out = []
    for bdir, el in pairs:
        n0 = len(vfx_out)
        _collect_batch(bdir, preview, bal, game_scale, el, report, vfx_out)
        for v in vfx_out[n0:]:
            v["element"] = el
    if not report["added_enemies"] and not report["vfx"]:
        raise tp.StateError("nothing to export: no accepted enemy, boss or vfx answers")
    d = out / "assets" / "mc_cast"
    d.mkdir(parents=True)
    if flipbooks:
        import flipbook_import as fb
        maps = {}
        used = []
        for v in vfx_out:
            # flipbooks=True or "default": per-element map; a dict: one fixed map
            m = flipbooks if isinstance(flipbooks, dict) else maps.setdefault(v["element"], fb.load_map(element=v["element"]))
            if v["preset"] in m:
                v["flipbook"] = fb._id(m[v["preset"]])
                used.append(m[v["preset"]])
        report["flipbooks"] = fb.import_into(out, used) if used else None
    (d / "balance.json").write_text(json.dumps(bal, ensure_ascii=False, indent=2), encoding="utf-8")
    (d / "vfx_pack.json").write_text(json.dumps(vfx_out, ensure_ascii=False, indent=2), encoding="utf-8")
    chs = report.pop("chapters_raw", [])
    keys = [r["claimKey"] for c in chs for r in c["rewards"]]
    if len(keys) != len(set(keys)):
        raise tp.StateError("two chapters share a reward claimKey")
    for ch in chs:
        missing = sorted({e for n in ch["nodes"] for e in n.get("enemyIds", [])} - set(bal["enemies"]))
        if missing:
            raise tp.StateError(f"chapter {ch['id']} uses enemies not in this export: {missing}")
    if chs:
        # first chapter also as factory_chapter.json, so older loaders keep working
        (d / "factory_chapter.json").write_text(json.dumps(chs[0], ensure_ascii=False, indent=2), encoding="utf-8")
        (d / "factory_chapters.json").write_text(json.dumps(chs, ensure_ascii=False, indent=2), encoding="utf-8")
        report["chapters"] = [{"id": c["id"], "title": c["title"], "nodes": len(c["nodes"])} for c in chs]
        report["chapter"] = report["chapters"][0]
    (out / "EXPORT_REPORT.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def _collect_batch(batch, preview, bal, game_scale, element, report, vfx_out):
    w = WaveRunner(Path(batch), Path(batch) / "_no_runs", None)
    report["plan_fingerprints"][str(batch)] = w.fp
    try:
        for t in w.tickets:
            kind = checks.tag_of(w.text[t.id])
            if kind not in ("enemy", "boss", "vfx", "chapter"):
                continue
            try:
                text, digest = _answer(w, t.id, preview)
            except tp.StateError as ex:
                report["skipped"].append({"ticket": t.id, "reason": str(ex)})
                continue
            res = checks.run_check(kind, text, w._known(t), sc.parse(w.text[t.id]))
            if not res["ok"]:
                raise tp.StateError(f"{t.id} no longer passes its check: {res['errors'][:3]}")
            report["sources"][t.id] = digest
            items = checks._as_list(checks.extract_json(text), kind)
            if kind == "chapter":
                if any(c["id"] == items[0]["id"] for c in report.setdefault("chapters_raw", [])):
                    raise tp.StateError(f"chapter id {items[0]['id']} appears twice")
                report["chapters_raw"].append(items[0])
                continue
            for x in items:
                if kind == "vfx":
                    if x["id"] in report["vfx"]:
                        raise tp.StateError(f"vfx id {x['id']} appears in two batches")
                    vfx_out.append({**res["details"][items.index(x)], "scale": x["scale"], "alpha": x["alpha"],
                                    "speed": x["speed"], "particleCount": x["particleCount"]})
                    report["vfx"].append(x["id"])
                    continue
                if x["id"] in bal["enemies"]:
                    raise tp.StateError(f"enemy id {x['id']} already exists in the game")
                entry = enemy_entry(x, element, boss=(kind == "boss"))
                bal["enemies"][x["id"]] = entry
                report["added_enemies"].append(x["id"])
                for v in sc.violations({"hp": entry["hp"], "atk": entry["power"], "def": entry["def"],
                                        "shield": entry["shield"], "interval": entry["interval"]},
                                       entry["type"], game_scale):
                    report["out_of_range"].append(f"{x['id']}: {v}")
    finally:
        w.close()


# ---------- load with the game's own EnemyCatalog ----------
_PATHS = config.load_paths()
WORKSHOP = _PATHS.workshop
MOD_SRC = _PATHS.mod_src
PROBE = """package local.mccast;
public final class ExportProbe {
    public static void main(String[] a) {
        var c = EnemyCatalog.loadDefault();
        for (String id : a) {
            var e = c.get(id);
            if (e == null) { System.out.println("MISSING " + id); System.exit(3); }
            System.out.println("OK " + id + " tier=" + e.tier() + " hp=" + e.hp() + " patterns=" + e.patterns().size());
        }
        System.out.println("TOTAL " + c.all().size());
    }
}
"""


def java_probe(out: Path, scratch: Path) -> str:
    """Compile the mod's real EnemyCatalog.java with gson and load the exported balance.json through it."""
    jdk = config.require_directory(WORKSHOP / "jdk21" / "bin", "FACTORY_WORKSHOP", "java-check")
    javac = config.require_file(jdk / "javac.exe" if os.name == "nt" else jdk / "javac",
                                "FACTORY_WORKSHOP", "java-check")
    java = config.require_file(jdk / "java.exe" if os.name == "nt" else jdk / "java",
                               "FACTORY_WORKSHOP", "java-check")
    mod_src = config.require_file(MOD_SRC, "FACTORY_MOD_SRC", "java-check")
    gson_candidates = list((WORKSHOP / ".cache" / "caches" / "modules-2" / "files-2.1" /
                           "com.google.code.gson").rglob("gson-*.jar"))
    if not gson_candidates:
        raise FileNotFoundError("FACTORY_WORKSHOP does not contain a Gson jar for java-check")
    gson = gson_candidates[0]
    rep = json.loads((Path(out) / "EXPORT_REPORT.json").read_text(encoding="utf-8"))
    scratch = Path(scratch)
    (scratch / "src" / "local" / "mccast").mkdir(parents=True, exist_ok=True)
    (scratch / "src" / "local" / "mccast" / "EnemyCatalog.java").write_bytes(mod_src.read_bytes())
    (scratch / "src" / "local" / "mccast" / "ExportProbe.java").write_text(PROBE, encoding="utf-8")
    cls = scratch / "classes"
    subprocess.run([str(javac), "-encoding", "UTF-8", "-cp", str(gson), "-d", str(cls),
                    str(scratch / "src" / "local" / "mccast" / "EnemyCatalog.java"),
                    str(scratch / "src" / "local" / "mccast" / "ExportProbe.java")], check=True,
                   capture_output=True, text=True)
    cp = ";".join([str(Path(out).resolve()), str(cls), str(gson)])
    r = subprocess.run([str(java), "-Xmx64m", "-cp", cp, "local.mccast.ExportProbe", *rep["added_enemies"]],
                       capture_output=True, text=True, encoding="utf-8")
    if r.returncode != 0:
        raise RuntimeError(r.stdout + r.stderr)
    return r.stdout


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="export_pack")
    ap.add_argument("out")
    ap.add_argument("batch", nargs="+", help="batch dir, or dir::element to give that batch its own element")
    ap.add_argument("--element", default="neutral", choices=ELEMENTS)
    ap.add_argument("--balance", default=str(sc.DEFAULT_BALANCE))
    ap.add_argument("--preview", action="store_true")
    ap.add_argument("--java-check", metavar="SCRATCH_DIR")
    ap.add_argument("--flipbooks", nargs="?", const="default", help="add TsubuNova flipbook particles (map file or default)")
    ap.add_argument("--asset-root", help="root directory for source assets covered by the licence manifest")
    ap.add_argument("--asset-manifest", help="JSON licence manifest for --asset-root")
    ap.add_argument("--source-audit", help="directory or ZIP to audit before export")
    a = ap.parse_args(argv)
    try:
        fbmap = None
        if a.flipbooks:
            import flipbook_import as fb
            fbmap = True if a.flipbooks == "default" else fb.load_map(Path(a.flipbooks), a.element)
        rep = export([Path(b) for b in a.batch], Path(a.out), Path(a.balance), a.element, a.preview, fbmap,
                     asset_root=Path(a.asset_root) if a.asset_root else None,
                     asset_manifest=Path(a.asset_manifest) if a.asset_manifest else None,
                     source_audit_path=Path(a.source_audit) if a.source_audit else None)
        if a.java_check and rep["added_enemies"]:
            rep["java_check"] = java_probe(Path(a.out), Path(a.java_check)).splitlines()
    except (tp.PlanError, tp.StateError, ValueError, OSError, RuntimeError) as ex:
        print(json.dumps({"error": str(ex)}, ensure_ascii=False))
        return 2
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
