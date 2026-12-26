"""Central path, version lock, portable env overrides, and tool discovery for MC-Factory.
Supports standalone packaging via env vars (MC_FACTORY_WORKSHOP, MC_FACTORY_JDK21, etc.)
while seamlessly reusing the existing workspace layout when unset.
"""
from __future__ import annotations
import os
import shutil
from pathlib import Path

FACTORY_ROOT = Path(__file__).resolve().parent.parent
OUTPUTS_ROOT = FACTORY_ROOT.parent
PROJECT_ROOT = OUTPUTS_ROOT.parent


def _env_path(var: str, default: Path) -> Path:
    val = os.environ.get(var, "").strip()
    return Path(val).expanduser().resolve() if val else default


# Existing verified directories (read-only reuse by default, env-overridable for standalone install)
MC_P0 = _env_path("MC_FACTORY_P0", OUTPUTS_ROOT / "MC-P0")
MC_WORKSHOP = _env_path("MC_FACTORY_WORKSHOP", OUTPUTS_ROOT / "MC-Workshop")
MC_CAMPAIGN_N4 = OUTPUTS_ROOT / "MC-Campaign-096-N4"
MC_CAMPAIGN_N5 = OUTPUTS_ROOT / "MC-Campaign-096-N5"
MC_CHAR_KIT = OUTPUTS_ROOT / "MC-Character-Kit"
MC_BALANCE = OUTPUTS_ROOT / "MC-Combat-Balance"
MC_AGENT_LAB = OUTPUTS_ROOT / "MC-Agent-Lab"

# External / installed tools (portable env overrides supported!)
JDK21_BIN = _env_path("MC_FACTORY_JDK21", MC_WORKSHOP / "jdk21" / "bin")
GRADLE_BIN = _env_path("MC_FACTORY_GRADLE", MC_WORKSHOP / "gradle" / "bin" / "gradle.bat")
GRADLE_CACHE = _env_path("MC_FACTORY_GRADLE_CACHE", MC_WORKSHOP / ".cache")
BLOCKBENCH_EXE = _env_path("MC_FACTORY_BLOCKBENCH", MC_WORKSHOP / "Blockbench" / "Blockbench_5.2.4_portable.exe")
GECKO_JAR = _env_path("MC_FACTORY_GECKO_JAR", MC_WORKSHOP / "Runtime-1.21.1" / "geckolib-neoforge-1.21.1-4.9.6.jar")
FOREMAN_MJS = _env_path("MC_FACTORY_FOREMAN", Path.home() / "Documents" / "新建文件夹" / "codex-foreman" / "foreman.mjs")
CODEX_SKILLS = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")) / "skills"
KIT_PY = _env_path("MC_FACTORY_KIT_PY", CODEX_SKILLS / "mc-character-kit" / "scripts" / "kit.py")
BALANCE_CJS = _env_path("MC_FACTORY_BALANCE_CJS", CODEX_SKILLS / "mc-combat-balance" / "scripts" / "run.cjs")
BALANCE_JSON = _env_path("MC_FACTORY_BALANCE_JSON", MC_BALANCE / "balance.json")
ROUTES_CSV = _env_path("MC_FACTORY_ROUTES_CSV", MC_AGENT_LAB / "foreman" / "分工表.csv")

# Factory-owned output directories (isolated candidate workspace)
SCHEMAS_DIR = FACTORY_ROOT / "schemas"
CACHE_DIR = FACTORY_ROOT / "cache"
REPORTS_DIR = FACTORY_ROOT / "reports"
DASHBOARD_DIR = FACTORY_ROOT / "dashboard"
EXAMPLES_DIR = FACTORY_ROOT / "examples"
WORK_DIR = FACTORY_ROOT / "work"
LOGS_DIR = REPORTS_DIR / "logs"

VERSION_LOCK = {
    "factory": "0.2.0",
    "minecraft": "1.21.1",
    "neoforge": "21.1.268",
    "java": "21",
    "geckolib": "4.9.6",
    "blockbench": "5.2.4",
    "gradle": "9.2.1",
}


def find_blender() -> Path | None:
    override = os.environ.get("MC_FACTORY_BLENDER", "").strip()
    if override and Path(override).is_file():
        return Path(override).resolve()
    hit = shutil.which("blender")
    if hit:
        return Path(hit)
    for base in (Path(r"C:\Program Files\Blender Foundation"), Path(r"D:\Blender"), Path(r"D:\Program Files\Blender Foundation")):
        if base.is_dir():
            found = sorted(base.rglob("blender.exe"), reverse=True)
            if found:
                return found[0]
    return None


def active_campaign() -> Path:
    return MC_CAMPAIGN_N5 if MC_CAMPAIGN_N5.is_dir() else MC_CAMPAIGN_N4


def ensure_dirs() -> None:
    for d in (CACHE_DIR, REPORTS_DIR, LOGS_DIR, DASHBOARD_DIR, WORK_DIR):
        d.mkdir(parents=True, exist_ok=True)
