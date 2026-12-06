"""Tests for private, bounded, tamper-evident audit logging."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from security.audit import GENESIS_HASH, AuditIntegrityError, AuditLogger


class AuditLoggerTests(unittest.TestCase):
    def test_file_tool_paths_are_logged_without_other_arguments_by_default(self) -> None:
        with TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "audit.jsonl"
            logger = AuditLogger(path)
            logger.record(
                event="tool_execution",
                tool_name="delete_personal_file",
                risk_level="sensitive",
                outcome="started",
                arguments={"path": r"C:\Users\owner\Documents\notes.txt", "unused": "private"},
            )

            entry = json.loads(path.read_text(encoding="utf-8"))

        self.assertEqual(
            entry["file_paths"],
            {"path": r"C:\Users\owner\Documents\notes.txt"},
        )
        self.assertNotIn("arguments", entry)
        self.assertNotIn("unused", entry)
        self.assertEqual(entry["previous_hash"], GENESIS_HASH)
        self.assertIn("record_hash", entry)

    def test_full_arguments_require_explicit_debug_mode(self) -> None:
        with TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "audit.jsonl"
            logger = AuditLogger(path, debug_arguments=True)
            logger.record(
                event="tool_execution",
                tool_name="gmail_send",
                risk_level="controlled",
                outcome="started",
                arguments={"to": "owner@example.com", "body": "private message"},
            )

            entry = json.loads(path.read_text(encoding="utf-8"))

        self.assertEqual(
            entry["arguments"],
            {"to": "owner@example.com", "body": "private message"},
        )

    def test_hash_chain_verifies_then_detects_record_tampering(self) -> None:
        with TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "audit.jsonl"
            logger = AuditLogger(path)
            self._record(logger, outcome="started")
            self._record(logger, outcome="succeeded")

            verification = logger.verify()
            self.assertEqual(verification.chained_record_count, 2)
            last_record = json.loads(path.read_text().splitlines()[-1])
            self.assertEqual(verification.head_hash, last_record["record_hash"])

            entries = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
            entries[0]["outcome"] = "denied"
            path.write_text(
                "".join(
                    json.dumps(
                        entry,
                        ensure_ascii=False,
                        sort_keys=True,
                        separators=(",", ":"),
                    )
                    + "\n"
                    for entry in entries
                ),
                encoding="utf-8",
            )

            with self.assertRaisesRegex(AuditIntegrityError, "hash does not match"):
                logger.verify()
            blocked_logger = AuditLogger(path)
            with self.assertRaisesRegex(AuditIntegrityError, "failed integrity"):
                self._record(blocked_logger, outcome="succeeded")

    def test_rotation_bounds_log_files_and_marks_discarded_history(self) -> None:
        with TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "audit.jsonl"
            logger = AuditLogger(path, max_bytes=512, backup_count=2)
            for index in range(12):
                logger.record(
                    event="tool_execution",
                    tool_name="read_file",
                    risk_level="observe",
                    outcome="succeeded",
                    arguments={"path": f"notes-{index}.txt"},
                )

            verification = logger.verify()
            log_files = [
                candidate
                for candidate in Path(temp_dir).glob("audit.jsonl*")
                if candidate.name != "audit.jsonl.head"
            ]
            self.assertLessEqual(len(log_files), 3)
            self.assertTrue(all(candidate.stat().st_size <= 512 for candidate in log_files))
            self.assertTrue(verification.history_truncated)
            self.assertLess(verification.record_count, 12)

    def test_legacy_records_are_read_and_new_records_start_a_chain(self) -> None:
        with TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "audit.jsonl"
            path.write_text(
                '{"timestamp":"before-chain","event":"tool_execution","tool":"read_file"}\n',
                encoding="utf-8",
            )
            logger = AuditLogger(path)
            self._record(logger, outcome="succeeded")

            verification = logger.verify()
            entries = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]

        self.assertEqual(verification.legacy_record_count, 1)
        self.assertEqual(verification.chained_record_count, 1)
        self.assertTrue(verification.history_truncated)
        self.assertEqual(entries[1]["previous_hash"], GENESIS_HASH)

    def test_oversized_debug_record_is_rejected_without_writing(self) -> None:
        with TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "audit.jsonl"
            logger = AuditLogger(path, debug_arguments=True, max_bytes=512)

            with self.assertRaisesRegex(OSError, "exceeds the configured"):
                logger.record(
                    event="tool_execution",
                    tool_name="gmail_send",
                    risk_level="controlled",
                    outcome="started",
                    arguments={"body": "x" * 1_000},
                )

            self.assertFalse(path.exists())

    @staticmethod
    def _record(logger: AuditLogger, *, outcome: str) -> None:
        logger.record(
            event="tool_execution",
            tool_name="read_file",
            risk_level="observe",
            outcome=outcome,
            arguments={"path": "notes.txt"},
        )


if __name__ == "__main__":
    unittest.main()
