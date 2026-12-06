"""The confirmation prompt masks digits but gives useful key feedback."""

import unittest
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from main import activate_owner_code, confirm_action, read_masked_code
from security.activation import OwnerCodeGate
from security.permissions import RiskLevel
from tools.project_editor import ProjectFileTools
from tools.registry import Tool


class OwnerCodePromptTests(unittest.TestCase):
    def test_masks_digits_and_supports_backspace(self) -> None:
        keys = iter(("1", "2", "3", "\b", "4", "\r"))
        output = StringIO()
        with patch("sys.stdout", output):
            code = read_masked_code("Code: ", key_reader=lambda: next(keys))
        self.assertEqual(code, "124")
        self.assertEqual(output.getvalue(), "Code: ***\b \b*\n")

    def test_owner_code_is_verified_once_when_jarvis_starts(self) -> None:
        with TemporaryDirectory() as temp_dir:
            gate = OwnerCodeGate(Path(temp_dir) / "owner_code.json")
            gate.enroll("483729")
            with patch("main.read_masked_code", return_value="483729"):
                self.assertTrue(activate_owner_code(gate))
            with patch("main.read_masked_code", return_value="000000"):
                self.assertFalse(activate_owner_code(gate))

    def test_explicit_permanent_delete_request_still_needs_approval(self) -> None:
        with TemporaryDirectory() as temp_dir:
            tool = Tool(
                "delete_file",
                "Delete a workspace file permanently.",
                RiskLevel.SENSITIVE,
                lambda _arguments: "deleted",
                frozenset({"path"}),
                {"path": str},
            )
            with patch("builtins.input", return_value="yes") as prompt:
                self.assertTrue(
                    confirm_action(
                        tool,
                        {"path": "old.txt"},
                        ProjectFileTools(Path(temp_dir)),
                    )
                )
            prompt.assert_called_once_with("Confirm permanent deletion of this exact file? [y/N] ")

    def test_other_deletes_receive_one_confirmation(self) -> None:
        with TemporaryDirectory() as temp_dir:
            tool = Tool(
                "delete_file",
                "Delete a workspace file permanently.",
                RiskLevel.SENSITIVE,
                lambda _arguments: "deleted",
                frozenset({"path"}),
                {"path": str},
            )
            with patch("builtins.input", return_value="yes") as prompt:
                self.assertTrue(
                    confirm_action(
                        tool,
                        {"path": "old.txt"},
                        ProjectFileTools(Path(temp_dir)),
                    )
                )
            prompt.assert_called_once()

    def test_project_patch_confirmation_hides_diff_until_tests_pass(self) -> None:
        with TemporaryDirectory() as temp_dir:
            output = StringIO()
            tool = Tool(
                "update_project_file",
                "Prepare a tested project patch.",
                RiskLevel.SENSITIVE,
                lambda _arguments: "patch",
                frozenset({"path", "content"}),
                {"path": str, "content": str},
            )
            with (
                patch("builtins.input", return_value="PROPOSE") as prompt,
                patch("sys.stdout", output),
            ):
                self.assertTrue(
                    confirm_action(
                        tool,
                        {"path": "core/feature.py", "content": "value = 1\n"},
                        ProjectFileTools(Path(temp_dir)),
                    )
                )
            prompt.assert_called_once_with("Type PROPOSE to generate and test this patch: ")
            self.assertNotIn("value = 1", output.getvalue())


if __name__ == "__main__":
    unittest.main()
