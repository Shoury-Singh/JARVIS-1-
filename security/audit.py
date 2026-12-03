"""Append-only, privacy-conscious JSON Lines audit events."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class AuditLogger:
    """Write minimal audit events; never persist prompts or tool arguments."""

    def __init__(self, file_path: Path) -> None:
        self._file_path = file_path

    def record(
        self,
        *,
        event: str,
        tool_name: str,
        risk_level: str,
        outcome: str,
        detail: str | None = None,
    ) -> None:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "event": event,
            "tool": tool_name,
            "risk_level": risk_level,
            "outcome": outcome,
        }
        if detail is not None:
            payload["detail"] = detail

        self._file_path.parent.mkdir(parents=True, exist_ok=True)
        with self._file_path.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(payload, ensure_ascii=False) + "\n")
