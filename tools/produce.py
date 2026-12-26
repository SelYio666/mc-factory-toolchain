"""One command from a theme to a checked, playable content pack.

  python produce.py <batch_id> <theme> <element> [--enemies 4 --vfx 4] [--minutes 40] [--no-game]

Steps, each written to <toolchain>/pack-<batch_id>/PRODUCE.log; a step that fails stops the run:
  1 plan      batch_templates.content_pack (game number ranges, element palette), approved as "owner"
  2 make      autopilot: send -> auto check -> AI review -> repair -> next wave (owner delegated AI review)
  3 export    export_pack -> <toolchain>/export-<batch_id>  (+ TsubuNova flipbooks)
  4 dryrun    chapter_dryrun: every branch reaches `complete`
  5 game      Minecraft client check: spawn, VFX, boss phases, whole chapter (needs ~3 GB free memory)
Running it again on the same batch continues where it stopped; finished steps are not repeated.
"""
from __future__ import annotations

import argparse
import ctypes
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
import chapter_dryrun  # noqa: E402
import export_pack  # noqa: E402
import scale as sc  # noqa: E402
import toolchain_plan as tp  # noqa: E402
from wave_runner import WaveRunner  # noqa: E402

ROOT = HERE.parent
OUTPUTS = ROOT.parents[1]
MOD = Path(os.environ.get("FACTORY_MOD") or (OUTPUTS / "MC-Factory" / "work" / "n5_v13_factory"))
WORKSHOP = Path(os.environ.get("FACTORY_WORKSHOP") or (OUTPUTS / "MC-Workshop"))
RUNS = Path(os.environ.get("FACTORY_FOREMAN") or (Path.home() / "Documents" / "新建文件夹" / "codex-foreman")) / "runs"


def free_gb() -> float:
    class MS(ctypes.Structure):
        _fields_ = [("l", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong),
                    ("avail", ctypes.c_ulonglong), ("tp", ctypes.c_ulonglong), ("ap", ctypes.c_ulonglong),
                    ("tv", ctypes.c_ulonglong), ("av", ctypes.c_ulonglong), ("ave", ctypes.c_ulonglong)]
    m = MS(); m.l = ctypes.sizeof(MS)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return m.avail / 2**30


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
        w = WaveRunner(batch, RUNS, None)
        try:
            w.approve(w.fp, a.owner)
        finally:
            w.close()
        log(f"PLAN {len(plan)} tickets, approved")
    # 2 make
    autopilot.main([str(batch), "--owner", a.owner, "--minutes", str(a.minutes), "--max-repairs", str(a.max_repairs)])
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
        rep = export_pack.export([f"{batch}::{a.element}"], dest, element=a.element, flipbooks=True)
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
    if free_gb() < 3.0:
        log(f"STOP only {free_gb():.1f} GB free; the game check needs ~3 GB. Run again later.")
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
