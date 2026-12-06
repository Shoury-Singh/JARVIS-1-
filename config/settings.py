"""Paths and defaults for the local JARVIS application."""

from dataclasses import dataclass
import os
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    project_dir: Path
    workspace_dir: Path
    voice_models_dir: Path
    audit_log: Path
    owner_record: Path
    owner_code_record: Path
    spotify_token_record: Path

    @classmethod
    def default(cls) -> "Settings":
        project_dir = Path(__file__).resolve().parents[1]
        local_app_data = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        return cls(
            project_dir=project_dir,
            workspace_dir=project_dir / "workspace",
            voice_models_dir=project_dir / "models" / "voices",
            audit_log=project_dir / "logs" / "audit.jsonl",
            owner_record=local_app_data / "JARVIS" / "owner.json",
            owner_code_record=local_app_data / "JARVIS" / "owner_code.json",
            spotify_token_record=local_app_data / "JARVIS" / "spotify_token.json",
        )
