"""Tests for the fixed, no-shell Windows diagnostic allowlist."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from security.permissions import RiskLevel
from tools.filesystem import WorkspaceFileTools
from tools.registry import build_default_registry
from tools.system_commands import SystemCommands


class SystemCommandsTests(unittest.TestCase):
    def test_runs_only_a_fixed_command_without_shell_or_arguments(self) -> None:
        command = SystemCommands()
        completed = SimpleNamespace(returncode=0, stdout="HOSTNAME\n", stderr="")
        with (
            patch("tools.system_commands.os.name", "nt"),
            patch("tools.system_commands.subprocess.run", return_value=completed) as run,
        ):
            self.assertEqual(command.run_diagnostic({"command": "hostname"}), "HOSTNAME")
        run.assert_called_once_with(
            ("hostname",),
            capture_output=True,
            check=False,
            shell=False,
            text=True,
            timeout=SystemCommands.TIMEOUT_SECONDS,
        )

    def test_rejects_scripts_arguments_and_unknown_commands(self) -> None:
        command = SystemCommands()
        with patch("tools.system_commands.subprocess.run") as run:
            for value in ("powershell", "ipconfig /all", "python script.py"):
                with self.subTest(value=value), self.assertRaisesRegex(ValueError, "Choose one"):
                    command.run_diagnostic({"command": value})
        run.assert_not_called()

    def test_runs_only_a_fixed_read_only_powershell_action(self) -> None:
        command = SystemCommands()
        completed = SimpleNamespace(returncode=0, stdout='{"ProcessName":"notepad"}\n')
        with (
            patch("tools.system_commands.os.name", "nt"),
            patch("tools.system_commands.subprocess.run", return_value=completed) as run,
        ):
            result = command.run_safe_powershell({"action": "running_processes"})
        self.assertIn("notepad", result)
        invocation = run.call_args.args[0]
        self.assertTrue(invocation[0].endswith(r"WindowsPowerShell\v1.0\powershell.exe"))
        self.assertIn("Get-Process", invocation[-1])
        self.assertFalse(run.call_args.kwargs["shell"])

    def test_rejects_arbitrary_powershell_input(self) -> None:
        command = SystemCommands()
        with patch("tools.system_commands.subprocess.run") as run:
            for value in ("Remove-Item C:\\data", "Get-Process; whoami", "powershell"):
                with self.subTest(value=value), self.assertRaisesRegex(ValueError, "Choose one"):
                    command.run_safe_powershell({"action": value})
        run.assert_not_called()

    def test_diagnostics_are_registered_as_approval_gated(self) -> None:
        with TemporaryDirectory() as temp_dir:
            registry = build_default_registry(
                WorkspaceFileTools(Path(temp_dir) / "workspace")
            )
        self.assertEqual(
            registry.get("run_system_diagnostic").risk_level,
            RiskLevel.CONTROLLED,
        )
        for name in (
            "run_safe_powershell",
            "read_clipboard",
            "inspect_active_window",
            "click_window_control",
            "type_window_text",
            "press_navigation_key",
            "open_windows_settings",
        ):
            with self.subTest(name=name):
                self.assertEqual(registry.get(name).risk_level, RiskLevel.CONTROLLED)
        with self.assertRaises(KeyError):
            registry.get("run_shell_command")


if __name__ == "__main__":
    unittest.main()
