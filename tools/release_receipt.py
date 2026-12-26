"""Create, verify, and replay a portable release evidence receipt."""
from __future__ import annotations

import argparse
import copy
import datetime as dt
import hashlib
import json
import math
import re
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

SCHEMA = "mc-factory.release-receipt.v1"
JOB_RE = re.compile(r"job-[a-z0-9]+-[a-z0-9]+")
SCHEMA_PATH = Path(__file__).resolve().parents[1] / "docs" / "release_receipt.schema.json"


class ReceiptError(ValueError):
    pass


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _canonical(data: dict) -> bytes:
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def content_hash(data: dict) -> str:
    value = copy.deepcopy(data)
    value.pop("content_sha256", None)
    return hashlib.sha256(_canonical(value)).hexdigest()


def _artifact(path: Path, kind: str, **extra) -> dict:
    path = Path(path).expanduser().resolve()
    if not path.is_file():
        raise ReceiptError(f"artifact is missing: {path}")
    return {"path": str(path), "kind": kind, "sha256": sha256_file(path), **extra}


def _integer(value, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ReceiptError(f"{field} must be a non-negative integer")
    return value


def _number(value, field: str) -> float | int:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise ReceiptError(f"{field} must be a non-negative number")
    return value


def _schema_validator() -> Draft202012Validator:
    try:
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError) as ex:
        raise ReceiptError(f"cannot read receipt schema {SCHEMA_PATH}: {ex}") from ex
    return Draft202012Validator(schema, format_checker=FormatChecker())


def _validate_schema(data: dict) -> None:
    error = next(iter(_schema_validator().iter_errors(data)), None)
    if error is not None:
        location = ".".join(str(part) for part in error.absolute_path) or "$"
        raise ReceiptError(f"receipt schema error at {location}: {error.message}")


def _read_json(path: Path) -> dict:
    try:
        value = json.loads(Path(path).read_bytes().decode("utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError) as ex:
        raise ReceiptError(f"cannot read JSON {path}: {ex}") from ex
    if not isinstance(value, dict):
        raise ReceiptError(f"JSON object expected: {path}")
    return value


def _require_gamecheck_pass(path: Path) -> None:
    report = _read_json(path)
    if report.get("status") != "PASS":
        raise ReceiptError(
            "GameTest report status must be PASS when "
            f"--require-gamecheck-pass is used: {report.get('status')!r}"
        )


def _accepted_answers(batch: Path) -> list[dict]:
    accepted = batch / "state" / "accepted"
    if not accepted.is_dir():
        return []
    out = []
    for record_path in sorted(accepted.glob("*.json")):
        record = _read_json(record_path)
        ticket = record.get("ticket")
        if not isinstance(ticket, str) or not ticket:
            raise ReceiptError(f"accepted record has no ticket: {record_path}")
        attempt = _integer(record.get("attempt"), f"{ticket}.attempt")
        result_path = batch / "outputs" / f"{ticket}-a{attempt}.txt"
        out.append({
            "ticket": ticket,
            "attempt": attempt,
            "reviewer": record.get("reviewer"),
            "plan_fingerprint": record.get("plan_fingerprint"),
            "result": _artifact(result_path, "answer", ticket=ticket, attempt=attempt),
            "acceptance": _artifact(record_path, "acceptance", ticket=ticket, attempt=attempt),
        })
    return out


def create_receipt(batch: Path, output: Path, *, export_dir: Path | None = None,
                   prompts=(), gamecheck: Path | None = None, reviewer_jobs=(),
                   models=(), credits=None, environment: dict | None = None,
                   require_gamecheck_pass: bool = False) -> dict:
    batch = Path(batch).expanduser().resolve()
    output = Path(output).expanduser().resolve()
    if require_gamecheck_pass and gamecheck is None:
        raise ReceiptError("--require-gamecheck-pass requires --gamecheck")
    if require_gamecheck_pass:
        _require_gamecheck_pass(Path(gamecheck).expanduser().resolve())
    plan_path = batch / "plan.json"
    answers = _accepted_answers(batch)
    receipt = {
        "schema": SCHEMA,
        "created_at": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(),
        "batch": str(batch),
        "plan": _artifact(plan_path, "plan"),
        "plan_fingerprints": sorted({a["plan_fingerprint"] for a in answers if isinstance(a["plan_fingerprint"], str)}),
        "answers": answers,
        "prompts": [_artifact(Path(path), "prompt") for path in prompts],
        "reviewer_jobs": list(reviewer_jobs),
        "models": list(models),
        "credits": None if credits is None else _number(credits, "credits"),
        "environment": dict(environment or {}),
    }
    if export_dir is not None:
        report_path = Path(export_dir).expanduser().resolve() / "EXPORT_REPORT.json"
        receipt["export_report"] = _artifact(report_path, "export_report")
        report = _read_json(report_path)
        assets = report.get("assets")
        if isinstance(assets, dict) and isinstance(assets.get("manifest"), str):
            receipt["asset_manifest"] = _artifact(Path(assets["manifest"]), "asset_manifest")
    if gamecheck is not None:
        receipt["gamecheck"] = _artifact(Path(gamecheck), "gamecheck")
    receipt["content_sha256"] = content_hash(receipt)
    _validate_schema(receipt)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return receipt


def _load_receipt(path: Path) -> dict:
    data = _read_json(Path(path))
    if data.get("schema") != SCHEMA:
        raise ReceiptError(f"unsupported receipt schema: {data.get('schema')!r}")
    _validate_schema(data)
    if not isinstance(data.get("content_sha256"), str) or data["content_sha256"] != content_hash(data):
        raise ReceiptError("receipt content hash does not match")
    if not isinstance(data.get("answers"), list):
        raise ReceiptError("answers must be a list")
    if not isinstance(data.get("reviewer_jobs"), list) or not all(isinstance(x, str) for x in data["reviewer_jobs"]):
        raise ReceiptError("reviewer_jobs must be a list of strings")
    for job in data["reviewer_jobs"]:
        if not JOB_RE.fullmatch(job):
            raise ReceiptError(f"bad reviewer job id: {job}")
    if data.get("credits") is not None:
        _number(data["credits"], "credits")
    for answer in data["answers"]:
        if not isinstance(answer, dict):
            raise ReceiptError("answer entry must be an object")
        _integer(answer.get("attempt"), "answer.attempt")
        for key in ("result", "acceptance"):
            if not isinstance(answer.get(key), dict):
                raise ReceiptError(f"answer.{key} must be an artifact")
    return data


def _artifacts(data: dict):
    yield data.get("plan")
    for answer in data.get("answers", []):
        yield answer.get("result")
        yield answer.get("acceptance")
    for key in ("prompts",):
        for artifact in data.get(key, []):
            yield artifact
    for key in ("export_report", "asset_manifest", "gamecheck"):
        if key in data:
            yield data[key]


def replay_receipt(path: Path) -> dict:
    data = _load_receipt(Path(path))
    checked = 0
    for artifact in _artifacts(data):
        if not isinstance(artifact, dict) or not isinstance(artifact.get("path"), str):
            raise ReceiptError("receipt contains an invalid artifact")
        file = Path(artifact["path"])
        if not file.is_file():
            raise ReceiptError(f"artifact is missing: {file}")
        actual = sha256_file(file)
        if actual != artifact.get("sha256"):
            raise ReceiptError(f"artifact changed: {file}")
        checked += 1
    return {"ok": True, "receipt": str(Path(path).resolve()), "artifacts_checked": checked,
            "answers_checked": len(data["answers"]), "reviewer_jobs": data["reviewer_jobs"],
            "content_sha256": data["content_sha256"]}


def verify_receipt(path: Path) -> dict:
    _load_receipt(Path(path))
    return replay_receipt(Path(path))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="release_receipt")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create")
    c.add_argument("batch")
    c.add_argument("output")
    c.add_argument("--export-dir")
    c.add_argument("--gamecheck")
    c.add_argument("--require-gamecheck-pass", action="store_true")
    c.add_argument("--prompt", action="append", default=[])
    c.add_argument("--reviewer-job", action="append", default=[])
    c.add_argument("--model", action="append", default=[])
    c.add_argument("--credits", type=float)
    c.add_argument("--environment", help="JSON object with toolchain and commit metadata")
    v = sub.add_parser("verify"); v.add_argument("receipt")
    r = sub.add_parser("replay"); r.add_argument("receipt")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "create":
            environment = json.loads(a.environment) if a.environment else {}
            if not isinstance(environment, dict):
                raise ReceiptError("--environment must be a JSON object")
            result = create_receipt(Path(a.batch), Path(a.output),
                                    export_dir=Path(a.export_dir) if a.export_dir else None,
                                    prompts=a.prompt, gamecheck=Path(a.gamecheck) if a.gamecheck else None,
                                    reviewer_jobs=a.reviewer_job, models=a.model, credits=a.credits,
                                    environment=environment,
                                    require_gamecheck_pass=a.require_gamecheck_pass)
            out = {"receipt": str(Path(a.output).resolve()), "content_sha256": result["content_sha256"]}
        elif a.cmd == "verify":
            out = verify_receipt(Path(a.receipt))
        else:
            out = replay_receipt(Path(a.receipt))
    except (ReceiptError, OSError, json.JSONDecodeError) as ex:
        print(json.dumps({"error": str(ex)}, ensure_ascii=False))
        return 2
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
