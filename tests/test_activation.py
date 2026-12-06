"""Owner enrollment must bind activation to one Windows account SID."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from security.activation import ActivationError, OwnerActivationGate, OwnerCodeGate


class OwnerActivationGateTests(unittest.TestCase):
    def test_enrolls_and_accepts_only_the_registered_sid(self) -> None:
        with TemporaryDirectory() as temp_dir:
            record = Path(temp_dir) / "owner.json"
            current_sid = ["S-1-5-21-owner"]
            gate = OwnerActivationGate(record, identity_provider=lambda: current_sid[0])

            self.assertFalse(gate.is_enrolled())
            gate.enroll_current_user()
            self.assertTrue(gate.is_enrolled())
            self.assertTrue(gate.is_current_owner())

            current_sid[0] = "S-1-5-21-other"
            self.assertFalse(gate.is_current_owner())

    def test_cannot_replace_existing_owner_with_another_account(self) -> None:
        with TemporaryDirectory() as temp_dir:
            record = Path(temp_dir) / "owner.json"
            first = OwnerActivationGate(record, identity_provider=lambda: "S-1-5-21-owner")
            first.enroll_current_user()
            other = OwnerActivationGate(record, identity_provider=lambda: "S-1-5-21-other")

            with self.assertRaises(ActivationError):
                other.enroll_current_user()
            self.assertTrue(first.is_current_owner())


class OwnerCodeGateTests(unittest.TestCase):
    def test_enrolls_hash_and_verifies_owner_code(self) -> None:
        with TemporaryDirectory() as temp_dir:
            record = Path(temp_dir) / "owner_code.json"
            gate = OwnerCodeGate(record)
            gate.enroll("483729")
            saved = record.read_text(encoding="utf-8")
            self.assertNotIn("483729", saved)
            self.assertTrue(gate.verify("483729"))
            self.assertFalse(gate.verify("111111"))

    def test_rejects_short_or_predictable_codes(self) -> None:
        with TemporaryDirectory() as temp_dir:
            gate = OwnerCodeGate(Path(temp_dir) / "owner_code.json")
            for code in ("123", "111111", "012345"):
                with self.subTest(code=code), self.assertRaises(ActivationError):
                    gate.enroll(code)


if __name__ == "__main__":
    unittest.main()
