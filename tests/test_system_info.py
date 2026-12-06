"""Tests for read-only system metrics."""

import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from tools.system_info import SystemInfo


class SystemInfoTests(unittest.TestCase):
    def test_reports_cpu_memory_and_battery(self) -> None:
        psutil = SimpleNamespace(
            cpu_percent=lambda interval: 12.5,
            virtual_memory=lambda: SimpleNamespace(
                used=4 * 1024**3,
                total=16 * 1024**3,
                percent=25,
            ),
            sensors_battery=lambda: SimpleNamespace(percent=82, power_plugged=True),
        )
        with patch.dict(sys.modules, {"psutil": psutil}):
            result = SystemInfo().get_status({})
        self.assertIn("CPU: 12%", result)
        self.assertIn("Memory: 25% (4.0 of 16.0 GB)", result)
        self.assertIn("Battery: 82% (charging)", result)

    def test_reports_when_battery_is_unavailable(self) -> None:
        psutil = SimpleNamespace(
            cpu_percent=lambda interval: 0,
            virtual_memory=lambda: SimpleNamespace(
                used=0,
                total=1024**3,
                percent=0,
            ),
            sensors_battery=lambda: None,
        )
        with patch.dict(sys.modules, {"psutil": psutil}):
            result = SystemInfo().get_status({})
        self.assertIn("Battery: not available", result)


if __name__ == "__main__":
    unittest.main()
