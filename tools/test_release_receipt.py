import json
import tempfile
import unittest
from pathlib import Path

import release_receipt


class ReleaseReceiptTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.batch = self.root / "batch"
        self.export = self.root / "export"
        (self.batch / "state" / "accepted").mkdir(parents=True)
        (self.batch / "outputs").mkdir()
        self.export.mkdir()
        self.plan = self.batch / "plan.json"
        self.plan.write_text(json.dumps([{"id": "E", "deps": [], "route": "human", "summary": "enemy"}], ensure_ascii=False), encoding="utf-8")
        answer = self.batch / "outputs" / "E-a1.txt"
        answer.write_text("answer", encoding="utf-8")
        (self.batch / "state" / "accepted" / "E.json").write_text(json.dumps({
            "ticket": "E", "attempt": 1, "plan_fingerprint": "fp",
            "reviewer": "owner", "result_sha256": release_receipt.sha256_file(answer),
        }), encoding="utf-8")
        (self.export / "EXPORT_REPORT.json").write_text(json.dumps({"added_enemies": ["ice"]}), encoding="utf-8")
        self.prompt = self.root / "prompt.txt"
        self.prompt.write_text("prompt", encoding="utf-8")
        self.gamecheck = self.root / "gamecheck.json"
        self.gamecheck.write_text(json.dumps({"status": "PASS"}), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_create_verify_and_replay(self):
        receipt_path = self.root / "RELEASE_RECEIPT.json"
        result = release_receipt.create_receipt(
            self.batch, receipt_path, export_dir=self.export, prompts=[self.prompt],
            gamecheck=self.gamecheck, reviewer_jobs=["job-a1-b2"],
            models=["claude-opus-5.5"], credits=1.5,
            environment={"jdk": "21", "gradle": "9.2.1", "minecraft": "1.21.1",
                         "neoforge": "21.1.268", "mod_commit": "abc123"},
        )
        self.assertEqual(result["schema"], "mc-factory.release-receipt.v1")
        self.assertTrue(release_receipt.verify_receipt(receipt_path)["ok"])
        replay = release_receipt.replay_receipt(receipt_path)
        self.assertEqual(replay["artifacts_checked"], 6)
        self.assertEqual(replay["reviewer_jobs"], ["job-a1-b2"])

    def test_tampered_answer_is_rejected(self):
        receipt_path = self.root / "RELEASE_RECEIPT.json"
        release_receipt.create_receipt(self.batch, receipt_path)
        (self.batch / "outputs" / "E-a1.txt").write_text("tampered", encoding="utf-8")
        with self.assertRaisesRegex(release_receipt.ReceiptError, "changed"):
            release_receipt.verify_receipt(receipt_path)

    def test_bool_cannot_be_used_as_integer(self):
        receipt_path = self.root / "RELEASE_RECEIPT.json"
        release_receipt.create_receipt(self.batch, receipt_path)
        data = json.loads(receipt_path.read_text(encoding="utf-8"))
        data["answers"][0]["attempt"] = True
        data.pop("content_sha256")
        data["content_sha256"] = release_receipt.content_hash(data)
        receipt_path.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaisesRegex(release_receipt.ReceiptError, "integer"):
            release_receipt.verify_receipt(receipt_path)

    def test_create_rejects_invalid_reviewer_job_before_writing(self):
        receipt_path = self.root / "RELEASE_RECEIPT.json"
        with self.assertRaisesRegex(release_receipt.ReceiptError, "schema error"):
            release_receipt.create_receipt(self.batch, receipt_path, reviewer_jobs=["bad-job-id"])
        self.assertFalse(receipt_path.exists())

    def test_require_gamecheck_pass_allows_pass_report(self):
        receipt_path = self.root / "RELEASE_RECEIPT.json"
        release_receipt.create_receipt(
            self.batch,
            receipt_path,
            gamecheck=self.gamecheck,
            require_gamecheck_pass=True,
        )
        self.assertTrue(receipt_path.exists())

    def test_require_gamecheck_pass_rejects_fail_skip_and_missing_status(self):
        receipt_path = self.root / "RELEASE_RECEIPT.json"
        for status in ("FAIL", "SKIP"):
            self.gamecheck.write_text(json.dumps({"status": status}), encoding="utf-8")
            with self.subTest(status=status), self.assertRaisesRegex(
                release_receipt.ReceiptError, "status must be PASS"
            ):
                release_receipt.create_receipt(
                    self.batch,
                    receipt_path,
                    gamecheck=self.gamecheck,
                    require_gamecheck_pass=True,
                )
            self.assertFalse(receipt_path.exists())

        self.gamecheck.write_text(json.dumps({"summary": {}}), encoding="utf-8")
        with self.assertRaisesRegex(release_receipt.ReceiptError, "status must be PASS"):
            release_receipt.create_receipt(
                self.batch,
                receipt_path,
                gamecheck=self.gamecheck,
                require_gamecheck_pass=True,
            )
        self.assertFalse(receipt_path.exists())

    def test_require_gamecheck_pass_requires_gamecheck_argument(self):
        receipt_path = self.root / "RELEASE_RECEIPT.json"
        with self.assertRaisesRegex(release_receipt.ReceiptError, "requires --gamecheck"):
            release_receipt.create_receipt(
                self.batch, receipt_path, require_gamecheck_pass=True
            )
        self.assertFalse(receipt_path.exists())

    def test_without_require_gamecheck_pass_remains_compatible(self):
        receipt_path = self.root / "RELEASE_RECEIPT.json"
        self.gamecheck.write_text(json.dumps({"status": "FAIL"}), encoding="utf-8")
        release_receipt.create_receipt(self.batch, receipt_path, gamecheck=self.gamecheck)
        self.assertTrue(receipt_path.exists())


if __name__ == "__main__":
    unittest.main()
