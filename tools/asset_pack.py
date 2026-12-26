"""P0-12 asset licence manifest + P1-06 offline pack.

assets_manifest.json:
  {"allowed_licenses": ["original", "CC0-1.0", "CC-BY-4.0", "MIT"],
   "assets": [{"path": "textures/hero01.png", "license": "original", "origin": "made in this project",
               "private": false, "sha256": "<64 hex>"}]}

check: every entry needs an allowed licence, an origin, private=false, a safe relative path and a matching hash.
pack:  zips ONLY manifest entries that pass check, plus a hash list. Any failure means no zip is written.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import zipfile
from pathlib import Path, PurePosixPath


class AssetError(ValueError):
    pass


def _sha(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _safe(rel: str) -> PurePosixPath:
    if not isinstance(rel, str) or not rel or "\\" in rel or ":" in rel:
        raise AssetError(f"bad path {rel!r}: use forward slashes, relative to the root")
    p = PurePosixPath(rel)
    if p.is_absolute() or any(part in ("", ".", "..") for part in p.parts):
        raise AssetError(f"bad path {rel!r}")
    return p


def check(root: Path, manifest: dict) -> list[dict]:
    root = Path(root).resolve()
    allowed = set(manifest.get("allowed_licenses", []))
    if not allowed:
        raise AssetError("manifest has no allowed_licenses")
    problems, ok, seen = [], [], set()
    for i, a in enumerate(manifest.get("assets", [])):
        try:
            rel = _safe(a.get("path"))
            if str(rel).lower() in seen:
                raise AssetError(f"{rel}: listed twice")
            seen.add(str(rel).lower())
            if a.get("private") is not False:
                raise AssetError(f"{rel}: private or unmarked asset cannot be packed")
            if a.get("license") not in allowed:
                raise AssetError(f"{rel}: licence {a.get('license')!r} is not allowed")
            if not isinstance(a.get("origin"), str) or not a["origin"].strip():
                raise AssetError(f"{rel}: origin is missing")
            f = (root / Path(*rel.parts)).resolve()
            if root not in f.parents or not f.is_file() or f.is_symlink():
                raise AssetError(f"{rel}: file missing or outside root")
            if _sha(f) != a.get("sha256"):
                raise AssetError(f"{rel}: file changed since it was listed")
            ok.append({"path": str(rel), "file": f, "sha256": a["sha256"], "license": a["license"]})
        except AssetError as ex:
            problems.append(f"#{i}: {ex}")
    if problems:
        raise AssetError("; ".join(problems))
    if not ok:
        raise AssetError("manifest lists no assets")
    return ok


def pack(root: Path, manifest: dict, out_zip: Path) -> dict:
    items = check(root, manifest)
    out_zip = Path(out_zip)
    if out_zip.exists():
        raise AssetError(f"{out_zip} already exists")
    listing = [{k: v for k, v in it.items() if k != "file"} for it in items]
    tmp = out_zip.with_suffix(out_zip.suffix + ".part")
    try:
        with zipfile.ZipFile(tmp, "x", zipfile.ZIP_DEFLATED) as z:
            for it in items:
                z.write(it["file"], it["path"])
            z.writestr("PACK_MANIFEST.json", json.dumps(listing, ensure_ascii=False, indent=2))
        tmp.replace(out_zip)
    finally:
        if tmp.exists():
            tmp.unlink()
    return {"zip": str(out_zip), "files": len(items), "sha256": _sha(out_zip)}


def add_entry(root: Path, rel: str, license: str, origin: str) -> dict:
    """Helper to fill a manifest row with the real hash. private is always false here; mark private by hand."""
    p = _safe(rel)
    return {"path": str(p), "license": license, "origin": origin, "private": False,
            "sha256": _sha(Path(root) / Path(*p.parts))}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="asset_pack")
    ap.add_argument("root")
    ap.add_argument("manifest")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    s = sub.add_parser("pack"); s.add_argument("out")
    s = sub.add_parser("entry"); s.add_argument("path"); s.add_argument("license"); s.add_argument("origin")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "entry":
            out = add_entry(Path(a.root), a.path, a.license, a.origin)
        else:
            m = json.loads(Path(a.manifest).read_bytes().decode("utf-8-sig"))
            out = ({"ok": True, "files": len(check(Path(a.root), m))} if a.cmd == "check"
                   else pack(Path(a.root), m, Path(a.out)))
    except (AssetError, FileExistsError) as ex:
        print(json.dumps({"error": str(ex)}, ensure_ascii=False))
        return 2
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
