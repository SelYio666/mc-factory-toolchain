"""Portable runtime paths for the MC-Factory toolchain.

The open-source checkout never guesses paths from a previous private workspace.
Set FACTORY_* variables when using a real Minecraft project or Foreman runtime.
Unset values resolve to folders under ``work/`` so offline commands remain portable.
"""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path


TOOL_ROOT = Path(__file__).resolve().parent
REPO_ROOT = TOOL_ROOT.parent


@dataclass(frozen=True)
class FactoryPaths:
    mod: Path
    workshop: Path
    foreman: Path
    mod_src: Path
    flipbooks: Path


def _path(name: str, default: Path) -> Path:
    value = os.environ.get(name)
    return Path(value).expanduser() if value else default


def load_paths() -> FactoryPaths:
    mod = _path("FACTORY_MOD", REPO_ROOT / "work" / "mod")
    workshop = _path("FACTORY_WORKSHOP", REPO_ROOT / "work" / "workshop")
    foreman = _path("FACTORY_FOREMAN", REPO_ROOT / "work" / "foreman")
    default_mod_src = mod / "src" / "main" / "java" / "local" / "mccast" / "EnemyCatalog.java"
    mod_src = _path("FACTORY_MOD_SRC", default_mod_src)
    flipbooks = _path(
        "FACTORY_FLIPBOOKS",
        workshop / "vendor" / "tsubunova-5.0.1" / "TsubuNova-Flipbooks.zip",
    )
    return FactoryPaths(mod=mod, workshop=workshop, foreman=foreman, mod_src=mod_src, flipbooks=flipbooks)


def require_file(path: Path, setting: str, purpose: str) -> Path:
    path = Path(path).expanduser()
    if not path.is_file():
        raise FileNotFoundError(
            f"{setting} must point to an existing file for {purpose}: {path}"
        )
    return path


def require_directory(path: Path, setting: str, purpose: str) -> Path:
    path = Path(path).expanduser()
    if not path.is_dir():
        raise FileNotFoundError(
            f"{setting} must point to an existing directory for {purpose}: {path}"
        )
    return path
