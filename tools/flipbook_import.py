"""Turn TsubuNova v5.0.1 PNG flipbooks (MIT) into Minecraft particle textures inside an export pack.

For each chosen flipbook it writes, under <pack>/assets/mc_cast/:
  textures/particle/fb_<name>_NN.png   cropped cells (2 px gutter removed), every `step`-th frame, resized
  particles/fb_<name>.json             the sprite list Minecraft loads
  flipbooks.json                        names + lifetime ticks, read by FactoryFlipbookList.java
and copies the upstream LICENSE to <pack>/THIRD_PARTY/TsubuNova-LICENSE.txt.

Names become `fb_<name>` with '-' changed to '_' (Minecraft ids allow only [a-z0-9_./-] and we keep it simple).
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import zipfile
from pathlib import Path

DEFAULT_ZIP = (Path(__file__).resolve().parents[3] / "MC-Workshop" / "vendor" / "tsubunova-5.0.1"
               / "TsubuNova-Flipbooks.zip")
ZIP_SHA256 = "fe0d6c4d14c4fdec1ea33e79b60044af074187f52cb66513e1d7b18939a462a0"
ROOT = "TsubuNova-5.0.1-Flipbooks/"
MAP_FILE = Path(__file__).resolve().parent / "flipbook_map.json"
MAX_LIFE = 40  # ticks; longer flipbooks are played faster
if os.environ.get("FACTORY_FLIPBOOKS"):
    DEFAULT_ZIP = Path(os.environ["FACTORY_FLIPBOOKS"])


def _id(name: str) -> str:
    if not re.fullmatch(r"[a-z0-9-]{2,40}", name):
        raise ValueError(f"bad flipbook name {name!r}")
    return name.replace("-", "_")


def verify_zip(path: Path = DEFAULT_ZIP) -> None:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    if h.hexdigest() != ZIP_SHA256:
        raise ValueError("TsubuNova-Flipbooks.zip does not match the v5.0.1 release checksum")


def import_into(pack: Path, names: list[str], zip_path: Path = DEFAULT_ZIP, step: int = 2, size: int = 128) -> dict:
    from PIL import Image

    verify_zip(zip_path)
    pack = Path(pack)
    tex = pack / "assets" / "mc_cast" / "textures" / "particle"
    desc = pack / "assets" / "mc_cast" / "particles"
    tex.mkdir(parents=True, exist_ok=True)
    desc.mkdir(parents=True, exist_ok=True)
    out = {"source": "TsubuNova v5.0.1 Flipbooks (MIT)", "names": [], "lifetime": {}}
    with zipfile.ZipFile(zip_path) as z:
        for name in dict.fromkeys(names):
            nid = _id(name)
            atlas = json.loads(z.read(f"{ROOT}{name}/Atlas.json"))
            sheet = Image.open(io.BytesIO(z.read(f"{ROOT}{name}/Atlas.png"))).convert("RGBA")
            cells = atlas["cells"][::step]
            sprites = []
            for i, c in enumerate(cells):
                img = sheet.crop((c["x"], c["y"], c["x"] + c["width"], c["y"] + c["height"])).resize(
                    (size, size), Image.LANCZOS)
                fn = f"fb_{nid}_{i:02d}"
                img.save(tex / f"{fn}.png", optimize=True)
                sprites.append(f"mc_cast:{fn}")
            (desc / f"fb_{nid}.json").write_text(json.dumps({"textures": sprites}, indent=1), encoding="utf-8")
            out["names"].append(nid)
            out["lifetime"][nid] = min(MAX_LIFE, max(10, round(float(atlas["end"]) * 20)))
        lic = pack / "THIRD_PARTY"
        lic.mkdir(exist_ok=True)
        (lic / "TsubuNova-LICENSE.txt").write_bytes(z.read(ROOT + "LICENSE"))
    (pack / "assets" / "mc_cast" / "flipbooks.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    return out


def load_map(path: Path = MAP_FILE, element: str | None = None) -> dict[str, str]:
    """preset -> TsubuNova flipbook name. An "by_element" section overrides presets for one element."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    m = {k: v for k, v in raw.items() if isinstance(v, str)}
    m.update(raw.get("by_element", {}).get(element or "", {}))
    for v in m.values():
        _id(v)
    return m
