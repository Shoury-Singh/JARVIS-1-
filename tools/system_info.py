"""Read-only local resource and battery status."""

from __future__ import annotations

from collections.abc import Mapping


class SystemInfo:
    def get_status(self, _arguments: Mapping[str, object]) -> str:
        try:
            import psutil
        except ImportError as exc:
            raise RuntimeError(
                'System status needs psutil. Install it with: '
                '.\\.venv\\Scripts\\python.exe -m pip install -e ".[system]"'
            ) from exc

        cpu_percent = psutil.cpu_percent(interval=0.1)
        memory = psutil.virtual_memory()
        memory_used_gb = memory.used / (1024**3)
        memory_total_gb = memory.total / (1024**3)
        lines = [
            f"CPU: {cpu_percent:.0f}%",
            f"Memory: {memory.percent:.0f}% ({memory_used_gb:.1f} of {memory_total_gb:.1f} GB)",
        ]
        battery = psutil.sensors_battery()
        if battery is None:
            lines.append("Battery: not available")
        else:
            power = "charging" if battery.power_plugged else "on battery"
            level = "unknown" if battery.percent is None else f"{battery.percent:.0f}%"
            lines.append(f"Battery: {level} ({power})")
        return "\n".join(lines)
