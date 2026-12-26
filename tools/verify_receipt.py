"""CLI wrapper for verifying a release receipt."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from release_receipt import ReceiptError, verify_receipt


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="verify_receipt")
    ap.add_argument("receipt")
    a = ap.parse_args(argv)
    try:
        result = verify_receipt(Path(a.receipt))
    except (ReceiptError, OSError) as ex:
        print(json.dumps({"error": str(ex)}, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
