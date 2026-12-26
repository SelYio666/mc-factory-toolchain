"""One command from a theme to a checked, playable content pack.

  python produce.py <batch_id> <theme> <element> [--enemies 4 --vfx 4] [--minutes 40] [--no-game]

Steps, each written to <toolchain>/pack-<batch_id>/PRODUCE.log; a step that fails stops the run:
  1 plan      batch_templates.content_pack (game number ranges, element palette), approved only with `--approve`
  2 make      autopilot: send -> auto check -> AI review -> repair -> next wave (owner delegated AI review)
  3 export    export_pack -> <toolchain>/export-<batch_id>  (+ TsubuNova flipbooks)
  4 dryrun    chapter_dryrun: every branch reaches `complete`
  5 game      Minecraft client check: spawn, VFX, boss phases, whole chapter (needs ~3 GiB free disk space and memory)
Running it again on the same batch continues where it stopped; finished steps are not repeated.
"""
from __future__ import annotations

import argparse
import shutil
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import autopilot  # noqa: E402
import batch_templates as bt  # noqa: E402
import config  # noqa: E402
import chapter_dryrun  # noqa: E402
import export_pack  # noqa: E402
import scale as sc  # noqa: E402
import toolchain_plan as tp  # noqa: E402
from wave_runner import WaveRunner  # noqa: E402

ROOT = HERE.parent
_PATHS = config.load_paths()
MOD = _PATHS.mod
WORKSHOP = _PATHS.workshop
RUNS = _PATHS.foreman / "runs"


def free_gb(path: Path | None = None) -> float:
    """Return free disk space in GiB using the cross-platform standard library."""
    target = Path(path or ROOT)
    while not target.exists() and target != target.parent:
        target = target.parent
    return shutil.disk_usage(target).free / 2**30


def available_memory_gb() -> float | None:
    """Return available physical memory in GiB when the host exposes it."""
    if os.name == "nt":
        import ctypes

        class MemoryStatus(ctypes.Structure):
            _fields_ = [
                ("length", ctypes.c_ulong), ("memory_load", ctypes.c_ulong),
                ("total", ctypes.c_ulonglong), ("available", ctypes.c_ulonglong),
                ("page_total", ctypes.c_ulonglong), ("page_available", ctypes.c_ulonglong),
                ("virtual_total", ctypes.c_ulonglong), ("virtual_available", ctypes.c_ulonglong),
                ("extended", ctypes.c_ulonglong),
            ]

        status = MemoryStatus()
        status.length = ctypes.sizeof(MemoryStatus)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return status.available / 2**30
        return None
    if hasattr(os, "sysconf"):
        try:
            return (os.sysconf("SC_AVPHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")) / 2**30
        except (ValueError, OSError):
            pass
    meminfo = Path("/proc/meminfo")
    if meminfo.is_file():
        for line in meminfo.read_text(encoding="ascii", errors="ignore").splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) / 2**20
    return None


def ensure_plan_approval(batch: Path, runs: Path, owner: str, approve: bool) -> bool:
    w = WaveRunner(Path(batch), Path(runs), None)
    try:
        status = w.status()
        if status["approved"]:
            return True
        if not approve:
            return False
        w.approve(w.fp, owner)
        return True
    finally:
        w.close()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="produce")
    ap.add_argument("batch_id")
    ap.add_argument("theme")
    ap.add_argument("element", choices=export_pack.ELEMENTS)
    ap.add_argument("--enemies", type=int, default=4)
    ap.add_argument("--vfx", type=int, default=4)
    ap.add_argument("--minutes", type=float, default=40)
    ap.add_argument("--max-repairs", type=int, default=4)
    ap.add_argument("--owner", default="owner")
    ap.add_argument("--approve", action="store_true", help="approve a newly generated or pending plan")
    ap.add_argument("--source-audit", help="directory or ZIP to audit before export")
    ap.add_argument("--no-game", action="store_true")
    a = ap.parse_args(argv)
    batch = ROOT / f"pack-{a.batch_id}"
    dest = ROOT / f"export-{a.batch_id}"
    batch.mkdir(exist_ok=True)
    logf = batch / "PRODUCE.log"

    def log(msg):
        line = time.strftime("%H:%M:%S ") + msg
        print(line, flush=True)
        with logf.open("a", encoding="utf-8") as f:
            f.write(line + "\n")

    # 1 plan
    if not (batch / "plan.json").is_file():
        plan = bt.content_pack(re.sub(r"[^a-z0-9_]", "_", a.batch_id), a.theme, a.enemies, a.vfx,
                               routes={"boss": "antigravity", "chapter": "antigravity"},
                               scale=sc.derive(), element=a.element)
        (batch / "plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    if not ensure_plan_approval(batch, RUNS, a.owner, a.approve):
        log("PLAN awaiting human approval; rerun with --approve after reviewing the plan")
        return 2
    log(f"PLAN {len(json.loads((batch / 'plan.json').read_text(encoding='utf-8')))} tickets, approved")
    # 2 make
    autopilot.main([str(batch), "--owner", a.owner, "--minutes", str(a.minutes),
                    "--max-repairs", str(a.max_repairs), "--runs", str(RUNS)])
    w = WaveRunner(batch, RUNS, None)
    try:
        st = {t["id"]: t["state"] for t in w.status()["tickets"]}
    finally:
        w.close()
    ext = {k: v for k, v in st.items() if not k.endswith(".signoff")}
    log("MAKE " + json.dumps(ext, ensure_ascii=False))
    if any(v != tp.ACCEPTED for v in ext.values()):
        log("STOP not every ticket is accepted; see autopilot.log, retry by hand or run again")
        return 2
    # 3 export
    if not dest.exists():
        asset_root = batch / "assets"
        asset_manifest = batch / "assets_manifest.json"
        if asset_root.exists() != asset_manifest.is_file():
            log("STOP assets and assets_manifest.json must be supplied together")
            return 2
        rep = export_pack.export([f"{batch}::{a.element}"], dest, element=a.element, flipbooks=True,
                                 asset_root=asset_root if asset_root.is_dir() else None,
                                 asset_manifest=asset_manifest if asset_manifest.is_file() else None,
                                 source_audit_path=Path(a.source_audit) if a.source_audit else None)
        log(f"EXPORT enemies={rep['added_enemies']} vfx={len(rep['vfx'])} chapters={[c['id'] for c in rep.get('chapters', [])]}"
            f" out_of_range={rep['out_of_range']}")
    # 4 dryrun
    dr = chapter_dryrun.dryrun(dest)
    log(f"DRYRUN ok={dr['ok']} branches={dr.get('branches')}")
    if not dr["ok"]:
        return 3
    if a.no_game:
        log("DONE (game check skipped)")
        return 0
    # 5 game
    if not MOD.is_dir():
        log(f"STOP FACTORY_MOD must point to a mod project for the game check: {MOD}")
        return 5
    if not WORKSHOP.is_dir():
        log(f"STOP FACTORY_WORKSHOP must point to the runtime tools for the game check: {WORKSHOP}")
        return 5
    disk_free = free_gb(MOD)
    if disk_free < 3.0:
        log(f"STOP only {disk_free:.1f} GiB disk space free; the game check needs ~3 GiB. Run again later.")
        return 4
    memory_free = available_memory_gb()
    if memory_free is not None and memory_free < 3.0:
        log(f"STOP only {memory_free:.1f} GiB memory available; the game check needs ~3 GiB. Run again later.")
        return 4
    bal = json.loads((dest / "assets" / "mc_cast" / "balance.json").read_text(encoding="utf-8"))
    rep = json.loads((dest / "EXPORT_REPORT.json").read_text(encoding="utf-8"))
    ids = rep["added_enemies"]
    boss = next((i for i in ids if bal["enemies"][i]["type"] == "boss"), None)
    env = dict(os.environ, JAVA_HOME=str(WORKSHOP / "jdk21"), GRADLE_USER_HOME=str(WORKSHOP / ".cache"),
               JAVA_TOOL_OPTIONS="-XX:ActiveProcessorCount=3 -Dfile.encoding=UTF-8")
    glog = MOD / f"produce_{a.batch_id}.log"
    args = [str(WORKSHOP / "gradle" / "bin" / "gradle.bat"), "--offline", "--max-workers=2", "--no-configuration-cache",
            "-Pv10Play", "-PfactoryCheck", "-PfactoryChapter", f"-PfactoryPack={dest}", f"-PfactoryIds={','.join(ids)}"]
    if boss:
        args += ["-PfactoryAttack", f"-PfactoryAttackId={boss}"]
    with glog.open("wb") as f:
        rc = subprocess.run(args + ["runClient"], cwd=MOD, env=env, stdout=f, stderr=subprocess.STDOUT, timeout=900).returncode
    text = glog.read_text(encoding="utf-8", errors="replace")
    result = re.search(r"MCF_RESULT status=(\w+)[^\n]*", text)
    chapters = re.findall(r"MCF_CHAPTER_DONE chapter=(\S+)", text)
    ok = rc == 0 and result and result.group(1) == "PASS" and len(chapters) == len(rep.get("chapters", []))
    log(f"GAME rc={rc} {result.group(0) if result else 'no MCF_RESULT'} chapters_done={chapters} log={glog.name}")
    log("DONE" if ok else "STOP game check failed")
    return 0 if ok else 5


if __name__ == "__main__":
    raise SystemExit(main())
