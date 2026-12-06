"""Approval-gated, fixed-list Windows diagnostic commands without a shell."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Mapping
from pathlib import Path


class SystemCommands:
    COMMANDS = {
        "whoami": ("whoami",),
        "hostname": ("hostname",),
        "ipconfig": ("ipconfig",),
        "tasklist": ("tasklist",),
    }
    MAX_OUTPUT_CHARS = 12_000
    TIMEOUT_SECONDS = 5
    POWERSHELL_ACTIONS = {
        "date_time": "Get-Date -Format o",
        "running_processes": (
            "Get-Process | Sort-Object ProcessName | Select-Object -First 30 "
            "ProcessName, Id, CPU, WorkingSet64 | ConvertTo-Json -Compress"
        ),
        "running_services": (
            "Get-Service | Where-Object Status -eq 'Running' | Sort-Object Name | "
            "Select-Object -First 30 Name, DisplayName, Status | ConvertTo-Json -Compress"
        ),
        "operating_system": (
            "Get-CimInstance Win32_OperatingSystem | "
            "Select-Object Caption, Version, LastBootUpTime | ConvertTo-Json -Compress"
        ),
    }

    def run_diagnostic(self, arguments: Mapping[str, object]) -> str:
        command = arguments.get("command")
        if not isinstance(command, str) or command.strip().casefold() not in self.COMMANDS:
            raise ValueError("Choose one of: whoami, hostname, ipconfig, or tasklist.")
        if os.name != "nt":
            raise OSError("Allowlisted system diagnostics are available only on Windows.")

        name = command.strip().casefold()
        result = subprocess.run(
            self.COMMANDS[name],
            capture_output=True,
            check=False,
            shell=False,
            text=True,
            timeout=self.TIMEOUT_SECONDS,
        )
        if result.returncode:
            raise OSError(f"{name} exited with status {result.returncode}.")
        output = result.stdout.strip() or result.stderr.strip()
        if not output:
            raise OSError(f"{name} returned no output.")
        if len(output) > self.MAX_OUTPUT_CHARS:
            output = output[: self.MAX_OUTPUT_CHARS] + "\n[Output truncated.]"
        return output

    def run_safe_powershell(self, arguments: Mapping[str, object]) -> str:
        action = arguments.get("action")
        if not isinstance(action, str) or action.strip().casefold() not in self.POWERSHELL_ACTIONS:
            raise ValueError(
                "Choose one of: date_time, running_processes, running_services, or "
                "operating_system."
            )
        if os.name != "nt":
            raise OSError("PowerShell actions are available only on Windows.")

        script = self.POWERSHELL_ACTIONS[action.strip().casefold()]
        output = self._run_powershell(script, self.MAX_OUTPUT_CHARS)
        if not output:
            raise OSError(f"The {action.strip()} PowerShell action returned no output.")
        return output

    def find_start_apps(self) -> list[dict[str, str]]:
        """Return exact Windows Start app names and IDs without accepting PowerShell input."""
        if os.name != "nt":
            raise OSError("Windows Start apps are available only on Windows.")
        script = (
            "$ErrorActionPreference = 'Stop'; Get-StartApps | Select-Object Name, AppID "
            "| ConvertTo-Json -Compress"
        )
        output = self._run_powershell(script, 100_000)
        if not output:
            return []
        import json

        try:
            parsed = json.loads(output)
        except json.JSONDecodeError as exc:
            raise OSError("Windows returned an invalid Start app list.") from exc
        if parsed is None:
            return []
        rows = parsed if isinstance(parsed, list) else [parsed]
        apps: list[dict[str, str]] = []
        for row in rows:
            if not isinstance(row, dict):
                raise OSError("Windows returned an invalid Start app entry.")
            name, app_id = row.get("Name"), row.get("AppID")
            if isinstance(name, str) and isinstance(app_id, str) and name and app_id:
                apps.append({"Name": name, "AppID": app_id})
        return apps

    @staticmethod
    def _run_powershell(script: str, output_limit: int) -> str:
        executable = (
            Path(os.environ.get("SystemRoot", r"C:\Windows"))
            / "System32"
            / "WindowsPowerShell"
            / "v1.0"
            / "powershell.exe"
        )
        result = subprocess.run(
            [
                str(executable),
                "-NoLogo",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "$ErrorActionPreference = 'Stop'; "
                "[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new(); "
                "try { "
                + script
                + " } catch { [Console]::Error.WriteLine($_.Exception.Message); exit 1 }",
            ],
            capture_output=True,
            check=False,
            encoding="utf-8",
            shell=False,
            text=True,
            timeout=10,
        )
        if result.returncode:
            raise OSError(f"PowerShell exited with status {result.returncode}.")
        output = result.stdout.strip()
        if len(output) > output_limit:
            output = output[:output_limit] + "\n[Output truncated.]"
        return output
