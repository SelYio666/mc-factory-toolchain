import json
import sys
import tempfile
import unittest
from pathlib import Path

import run_gametest


class RunGameTestTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.input = self.root / "latest.log"
        self.output = self.root / "run" / "GAME_TEST_REPORT.json"

    def tearDown(self):
        self.tmp.cleanup()

    def _command(self, code: str, *args: str) -> list[str]:
        return [sys.executable, "-c", code, *args]

    def test_runs_without_shell_and_writes_pass_report(self):
        self.input.write_text("[GameTest] PASS smoke\n", encoding="utf-8")
        code, report, error = run_gametest.run_gametest(
            [self.input],
            self.output,
            self._command("import pathlib; pathlib.Path(r'{}').exists()".format(self.input)),
        )
        self.assertEqual(code, 0)
        self.assertEqual(report["status"], "PASS")
        self.assertIsNone(error)
        self.assertEqual(json.loads(self.output.read_text(encoding="utf-8"))["status"], "PASS")

    def test_command_failure_still_produces_report_and_returns_failure(self):
        self.input.write_text("[GameTest] PASS smoke\n", encoding="utf-8")
        code, report, error = run_gametest.run_gametest(
            [self.input],
            self.output,
            self._command("raise SystemExit(7)"),
        )
        self.assertEqual(code, 7)
        self.assertEqual(report["status"], "PASS")
        self.assertIsNone(error)
        self.assertTrue(self.output.exists())

    def test_report_failure_returns_one_even_when_command_succeeds(self):
        self.input.write_text("[GameTest] FAIL smoke: broken\n", encoding="utf-8")
        code, report, error = run_gametest.run_gametest(
            [self.input],
            self.output,
            self._command("pass"),
        )
        self.assertEqual(code, 1)
        self.assertEqual(report["status"], "FAIL")
        self.assertIsNone(error)

    def test_missing_input_returns_report_error(self):
        code, report, error = run_gametest.run_gametest(
            [self.input],
            self.output,
            self._command("pass"),
        )
        self.assertEqual(code, 2)
        self.assertIsNone(report)
        self.assertIn("source is missing", error)
        self.assertFalse(self.output.exists())

    def test_empty_command_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "no GameTest command"):
            run_gametest.run_gametest([self.input], self.output, [])


if __name__ == "__main__":
    unittest.main()
