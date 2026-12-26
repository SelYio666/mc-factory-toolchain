"""Read local Foreman job records and launch Foreman CLI jobs. Python 3.11+ standard library only."""
from __future__ import annotations

import ctypes
import datetime
import hashlib
import json
import os
import re
import subprocess
import time
from pathlib import Path

DEFAULT_FOREMAN = Path(os.environ.get("FACTORY_FOREMAN") or (Path.home() / "Documents" / "新建文件夹" / "codex-foreman"))
JOB_RE = re.compile(r"job-[a-z0-9]+-[a-z0-9]+")
LAUNCH_RE = re.compile(r"已派单 (job-[a-z0-9]+-[a-z0-9]+)")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def pid_alive(pid) -> bool:
    """Windows-safe liveness check. Never uses os.kill(pid, 0), which sends Ctrl+C on Windows."""
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        return False
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    k32 = ctypes.windll.kernel32
    h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    try:
        code = ctypes.c_ulong()
        return bool(k32.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == 259  # STILL_ACTIVE
    finally:
        k32.CloseHandle(h)


def _json(path: Path):
    return json.loads(path.read_bytes().decode("utf-8-sig")) if path.is_file() else None


def read_job(runs: Path, job_id: str, alive=pid_alive) -> dict | None:
    """One normalized receipt from the raw run folder, or None if the folder is missing."""
    if not isinstance(job_id, str) or not JOB_RE.fullmatch(job_id):
        raise ValueError("bad job id")
    d = Path(runs) / job_id
    meta = _json(d / "meta.json")
    if meta is None:
        return None
    res = _json(d / "result.json")
    if res is None:
        status = "running" if alive(meta.get("ownerPid")) else "unknown"
    else:
        status = res.get("status")
    prompt = (d / "prompt.txt").read_bytes() if (d / "prompt.txt").is_file() else b""
    out = (d / "stdout.log").read_bytes() if (d / "stdout.log").is_file() else b""
    started = meta.get("startedAt")
    start_ms = None
    if isinstance(started, str):
        try:
            start_ms = round(datetime.datetime.fromisoformat(started.replace("Z", "+00:00")).timestamp() * 1000)
        except ValueError:
            start_ms = None
    res = res or {}
    credits = res.get("credits")
    if isinstance(credits, bool) or not isinstance(credits, (int, float)) or credits != credits or credits < 0:
        credits = None
    return {
        "job_id": job_id, "label": meta.get("label"), "agent": meta.get("agent"), "cwd": meta.get("cwd"),
        "allow_write": meta.get("allowWrite"), "requested_model": meta.get("model"),
        "model": res.get("model"), "status": status, "exit_code": res.get("exitCode"),
        "error": res.get("error"), "duration_ms": res.get("durationMs"), "credits": credits,
        "start_ms": start_ms, "prompt": prompt, "output": out,
    }


def list_jobs(runs: Path) -> list[str]:
    runs = Path(runs)
    if not runs.is_dir():
        return []
    return sorted(p.name for p in runs.iterdir() if p.is_dir() and JOB_RE.fullmatch(p.name))


def active_jobs(runs: Path, alive=pid_alive) -> list[str]:
    """Jobs from ANY session that are still running: no result.json and the owner process is alive."""
    out = []
    for j in list_jobs(runs):
        d = Path(runs) / j
        if (d / "result.json").is_file():
            continue
        meta = _json(d / "meta.json")
        if meta and alive(meta.get("ownerPid")):
            out.append(j)
    return out


def find_by_label(runs: Path, label: str, cwd: Path) -> list[str]:
    """Jobs whose label and working folder match one send attempt. Used for human recovery only."""
    want = str(Path(cwd).resolve()).lower()
    hits = []
    for j in list_jobs(runs):
        meta = _json(Path(runs) / j / "meta.json") or {}
        if meta.get("label") == label and str(Path(meta.get("cwd", "")).resolve()).lower() == want:
            hits.append(j)
    return hits


def cli_launcher(foreman: Path = DEFAULT_FOREMAN, node: str = "node"):
    """Start `foreman run --wait` as its own process so the job keeps an owner after this script exits."""
    def launch(agent, prompt, cwd, label, model, timeout_sec, log_path: Path):
        args = [node, str(Path(foreman) / "foreman.mjs"), "run", agent, prompt,
                f"--cwd={cwd}", f"--label={label}", f"--timeout={timeout_sec}", f"--wait={timeout_sec + 60}"]
        if model:
            args.append(f"--model={model}")
        flags = 0
        if os.name == "nt":
            flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
        log = open(log_path, "xb")
        try:
            subprocess.Popen(args, cwd=str(foreman), stdout=log, stderr=subprocess.STDOUT,
                             stdin=subprocess.DEVNULL, creationflags=flags, close_fds=True)
        finally:
            log.close()
    return launch


def wait_launch_id(log_path: Path, timeout_sec: float = 30.0, sleep=time.sleep) -> str | None:
    end = time.monotonic() + timeout_sec
    while True:
        if Path(log_path).is_file():
            m = LAUNCH_RE.search(Path(log_path).read_bytes().decode("utf-8", "replace"))
            if m:
                return m.group(1)
        if time.monotonic() >= end:
            return None
        sleep(0.5)
