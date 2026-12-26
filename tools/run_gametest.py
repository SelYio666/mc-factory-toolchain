"""Run an external GameTest command and normalize its evidence."""
from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path

import gametest_report


def _command_arguments(command: list[str]) -> list[str]:
    if command and command[0] == "--":
        command = command[1:]
    if not command:
        raise ValueError("no GameTest command was provided after --")
    return command


def run_gametest(
    inputs: list[str | Path],
    output: str | Path,
    command: list[str],
    *,
    cwd: str | Path | None = None,
) -> tuple[int, dict[str, object] | None, str | None]:
    """Run a command, then build a report even when the command fails.

    The returned exit code is non-zero when the command failed, report creation
    failed, or the resulting GameTest report has status ``FAIL``.
    """
    command = _command_arguments(command)
    try:
        completed = subprocess.run(command, cwd=cwd, check=False)
        command_code = completed.returncode
    except OSError as ex:
        command_code = 127
        command_error = f"cannot execute GameTest command: {ex}"
    else:
        command_error = None

    report = None
    report_error = command_error
    try:
        report = gametest_report.write_report(inputs, output)
    except (gametest_report.GameTestReportError, OSError) as ex:
        report_error = str(ex)

    result = {
        "command": command,
        "command_returncode": command_code,
        "report": str(Path(output).expanduser().resolve()),
        "report_status": report["status"] if report else None,
    }
    if report_error:
        result["report_error"] = report_error
    print(json.dumps(result, ensure_ascii=False))

    if command_code != 0:
        return command_code, report, report_error
    if report is None:
        return 2, report, report_error
    if report["status"] == "FAIL":
        return 1, report, None
    return 0, report, None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run a GameTest command and write GAME_TEST_REPORT.json"
    )
    parser.add_argument(
        "--input",
        dest="inputs",
        action="append",
        required=True,
        help="GameTest/JUnit/JSON/log source to parse after the command finishes",
    )
    parser.add_argument("--output", required=True, help="normalized report JSON path")
    parser.add_argument("--cwd", help="working directory for the external command")
    parser.add_argument("command", nargs=argparse.REMAINDER, help="command after --")
    args = parser.parse_args(argv)
    try:
        return run_gametest(args.inputs, args.output, args.command, cwd=args.cwd)[0]
    except ValueError as ex:
        parser.error(str(ex))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
