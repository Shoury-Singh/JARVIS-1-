"""Paths and defaults for the local JARVIS application."""

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    project_dir: Path
    audit_log: Path

    @classmethod
    def default(cls) -> "Settings":
        project_dir = Path(__file__).resolve().parents[1]
        return cls(project_dir=project_dir, audit_log=project_dir / "logs" / "audit.jsonl")
