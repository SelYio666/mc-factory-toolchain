"""Normalize GameTest and CI results into a portable release artifact."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Iterable

SCHEMA = "mc-factory.gametest-report.v1"
_STATUS = {"pass": "PASS", "passed": "PASS", "success": "PASS", "successful": "PASS", "ok": "PASS", "true": "PASS", "fail": "FAIL", "failed": "FAIL", "failure": "FAIL", "error": "FAIL", "errored": "FAIL", "false": "FAIL", "skip": "SKIP", "skipped": "SKIP", "ignored": "SKIP", "pending": "SKIP"}
_MARKER_RE = re.compile(r"\[GameTest\]\s+(?P<status>PASS|FAIL|SKIP)\s+(?P<body>.+?)\s*$", re.IGNORECASE)
_DURATION_RE = re.compile(r"(?:^|\s)duration\s*=\s*(?P<value>\d+(?:\.\d+)?)\s*ms\b", re.IGNORECASE)
_REASON_RE = re.compile(r"(?:^|\s)(?:reason|message|error)\s*=\s*(?P<value>.+?)\s*$", re.IGNORECASE)


class GameTestReportError(ValueError):
    """Raised when source evidence cannot be converted into a report."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _canonical(data: dict[str, Any]) -> bytes:
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def content_hash(data: dict[str, Any]) -> str:
    value = dict(data)
    value.pop("content_sha256", None)
    return hashlib.sha256(_canonical(value)).hexdigest()


def _status(value: Any) -> str | None:
    if isinstance(value, bool):
        return "PASS" if value else "FAIL"
    if isinstance(value, str):
        return _STATUS.get(value.strip().lower())
    return None


def _duration_ms(value: Any, *, seconds: bool = False) -> int | None:
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number < 0:
        return None
    if seconds:
        number *= 1000
    return int(round(number))


def _message(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, dict):
        value = value.get("message") or value.get("reason") or value.get("detail") or value.get("error")
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _test(name: Any, status: Any, *, source: str, duration_ms: int | None = None, message: Any = None) -> dict[str, Any]:
    normalized_status = _status(status)
    if normalized_status is None:
        raise GameTestReportError(f"unknown test status for {name!r}: {status!r}")
    text = str(name).strip() if name is not None else ""
    if not text:
        raise GameTestReportError("test result has no name")
    result: dict[str, Any] = {"name": text, "status": normalized_status, "source": source}
    if duration_ms is not None:
        result["duration_ms"] = duration_ms
    normalized_message = _message(message)
    if normalized_message:
        result["message"] = normalized_message
    return result


def _json_records(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, list):
        return [item for item in value if isinstance(item, dict)]
    if not isinstance(value, dict):
        return []
    for key in ("tests", "results", "testResults", "test_results", "cases"):
        candidate = value.get(key)
        if isinstance(candidate, list):
            return [item for item in candidate if isinstance(item, dict)]
    return []


def _parse_json(path: Path) -> list[dict[str, Any]]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError) as ex:
        raise GameTestReportError(f"cannot read JSON report {path}: {ex}") from ex
    records = _json_records(value)
    tests = []
    for record in records:
        name = record.get("name") or record.get("test") or record.get("id") or record.get("displayName")
        raw_status = record.get("status") or record.get("result") or record.get("outcome")
        if raw_status is None:
            for key in ("passed", "success", "ok"):
                if key in record:
                    raw_status = record[key]
                    break
        duration = record.get("duration_ms")
        if duration is None:
            duration = record.get("durationMs")
        if duration is None:
            duration = record.get("duration")
        tests.append(_test(name, raw_status, source=str(path), duration_ms=_duration_ms(duration), message=record.get("message") or record.get("error") or record.get("reason")))
    return tests


def _parse_junit(path: Path) -> list[dict[str, Any]]:
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError) as ex:
        raise GameTestReportError(f"cannot read JUnit XML report {path}: {ex}") from ex
    cases = [element for element in root.iter() if element.tag.rsplit("}", 1)[-1] == "testcase"]
    tests = []
    for case in cases:
        name = case.attrib.get("name", "")
        classname = case.attrib.get("classname", "").strip()
        full_name = f"{classname}.{name}" if classname and name else name or classname
        children = {element.tag.rsplit("}", 1)[-1]: element for element in case}
        failure = children.get("failure")
        if failure is None:
            failure = children.get("error")
        skipped = children.get("skipped")
        if failure is not None:
            status = "FAIL"
            message = (failure.text or "").strip() or failure.attrib.get("message")
        elif skipped is not None:
            status = "SKIP"
            message = skipped.attrib.get("message") or skipped.attrib.get("reason") or (skipped.text or "").strip()
        else:
            status = "PASS"
            message = None
        tests.append(_test(full_name, status, source=str(path), duration_ms=_duration_ms(case.attrib.get("time"), seconds=True), message=message))
    return tests


def _parse_log(path: Path) -> list[dict[str, Any]]:
    try:
        lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    except OSError as ex:
        raise GameTestReportError(f"cannot read log {path}: {ex}") from ex
    tests = []
    for line in lines:
        marker = _MARKER_RE.search(line)
        if not marker:
            continue
        status = marker.group("status")
        body = marker.group("body").strip()
        duration_match = _DURATION_RE.search(body)
        duration = _duration_ms(duration_match.group("value")) if duration_match else None
        if duration_match:
            body = (body[:duration_match.start()] + body[duration_match.end():]).strip()
        if ":" in body:
            name, message = body.split(":", 1)
            name, message = name.strip(), message.strip()
        else:
            name = body
            reason_match = _REASON_RE.search(body)
            if reason_match:
                message = reason_match.group("value").strip()
                name = body[:reason_match.start()].strip()
            else:
                message = None
        tests.append(_test(name, status, source=str(path), duration_ms=duration, message=message))
    return tests


def _format_for(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in {".xml", ".junit"}:
        return "junit"
    if suffix == ".json":
        return "json"
    return "log"


def _parse_source(path: Path) -> tuple[str, list[dict[str, Any]]]:
    if not path.is_file():
        raise GameTestReportError(f"source is missing: {path}")
    format_name = _format_for(path)
    parser = {"junit": _parse_junit, "json": _parse_json, "log": _parse_log}[format_name]
    return format_name, parser(path)


def build_report(paths: Iterable[str | Path]) -> dict[str, Any]:
    source_paths = [Path(path).expanduser().resolve() for path in paths]
    if not source_paths:
        raise GameTestReportError("no input sources")
    tests: list[dict[str, Any]] = []
    sources: list[dict[str, Any]] = []
    for path in source_paths:
        format_name, parsed = _parse_source(path)
        tests.extend(parsed)
        sources.append({"path": str(path), "format": format_name, "sha256": _sha256(path), "tests": len(parsed)})
    if not tests:
        raise GameTestReportError("no test results found in input sources")
    summary = {
        "total": len(tests),
        "passed": sum(item["status"] == "PASS" for item in tests),
        "failed": sum(item["status"] == "FAIL" for item in tests),
        "skipped": sum(item["status"] == "SKIP" for item in tests),
    }
    if summary["failed"]:
        overall = "FAIL"
    elif summary["passed"]:
        overall = "PASS"
    else:
        overall = "SKIP"
    report: dict[str, Any] = {
        "schema": SCHEMA,
        "generated_at": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(),
        "status": overall,
        "summary": summary,
        "sources": sources,
        "tests": tests,
    }
    report["content_sha256"] = content_hash(report)
    return report


def write_report(paths: Iterable[str | Path], output: str | Path) -> dict[str, Any]:
    report = build_report(paths)
    destination = Path(output).expanduser().resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Normalize GameTest, JUnit, JSON, or log evidence into GAME_TEST_REPORT.json")
    parser.add_argument("inputs", nargs="+", help="GameTest/JUnit/JSON/log source files")
    parser.add_argument("--output", required=True, help="output JSON report path")
    args = parser.parse_args(argv)
    try:
        report = write_report(args.inputs, args.output)
    except (GameTestReportError, OSError) as ex:
        print(f"gametest_report: {ex}", file=sys.stderr)
        return 2
    print(json.dumps({"report": str(Path(args.output).expanduser().resolve()), "status": report["status"], "tests": report["summary"]["total"]}, ensure_ascii=False))
    return 1 if report["status"] == "FAIL" else 0


if __name__ == "__main__":
    raise SystemExit(main())
