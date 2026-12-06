"""Read-only file-name search for personal folders or local fixed drives."""

from __future__ import annotations

import os
import re
import time
from collections import deque
from collections.abc import Callable, Mapping
from pathlib import Path


class ComputerFileSearch:
    """Search file names without opening file contents or following reparse points."""

    MAX_ENTRIES = 250_000
    MAX_SECONDS = 45.0
    MAX_RESULTS = 30
    SKIP_DIR_NAMES = frozenset(
        {
            "$recycle.bin",
            "system volume information",
            "windows",
            "program files",
            "program files (x86)",
            "programdata",
            "perflogs",
            "recovery",
            "$winreagent",
            "appdata",
            ".git",
            ".venv",
            "venv",
            "node_modules",
            "__pycache__",
            "$temporary internet files",
        }
    )
    FILE_ATTRIBUTE_HIDDEN = 0x2
    FILE_ATTRIBUTE_SYSTEM = 0x4
    FILE_ATTRIBUTE_REPARSE_POINT = 0x400

    def __init__(
        self,
        *,
        home: Path | None = None,
        workspace: Path | None = None,
        progress: Callable[[str], None] | None = None,
        drive_roots: Callable[[], list[Path]] | None = None,
    ) -> None:
        self._home = (home or Path.home()).resolve()
        self._workspace = workspace.resolve() if workspace else None
        self._progress = progress or (lambda _message: None)
        self._drive_roots_provider = drive_roots or self._fixed_drive_roots

    def search(self, arguments: Mapping[str, object]) -> str:
        query = arguments.get("query")
        scope = arguments.get("scope")
        if not isinstance(query, str) or not query.strip():
            raise ValueError("Enter the file name or words to search for.")
        if scope not in {"personal", "computer"}:
            raise ValueError("Search scope must be 'personal' or 'computer'.")

        roots = self._personal_roots() if scope == "personal" else self._drive_roots_provider()
        if not roots:
            return "I couldn't find any accessible folders to search on this computer."
        scope_label = "your personal folders" if scope == "personal" else "accessible local drives"
        self._progress(f"Searching file names in {scope_label}…")
        terms = [part for part in re.findall(r"[\w]+", query.casefold()) if part not in {"at", "the", "a", "an"}]
        if not terms:
            terms = [query.casefold()]
        started = time.monotonic()
        visited = 0
        pending = deque(roots)
        matches: list[tuple[Path, int]] = []

        while pending and visited < self.MAX_ENTRIES and time.monotonic() - started < self.MAX_SECONDS:
            folder = pending.popleft()
            try:
                with os.scandir(folder) as entries:
                    for entry in entries:
                        visited += 1
                        if visited >= self.MAX_ENTRIES or time.monotonic() - started >= self.MAX_SECONDS:
                            break
                        name = entry.name
                        if name.startswith("."):
                            continue
                        try:
                            metadata = entry.stat(follow_symlinks=False)
                        except OSError:
                            continue
                        attributes = getattr(metadata, "st_file_attributes", 0)
                        if attributes & (self.FILE_ATTRIBUTE_HIDDEN | self.FILE_ATTRIBUTE_SYSTEM | self.FILE_ATTRIBUTE_REPARSE_POINT):
                            continue
                        if entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            if name.casefold() in self.SKIP_DIR_NAMES:
                                continue
                            pending.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False) and self._name_matches(name, terms):
                            matches.append((Path(entry.path), metadata.st_size))
                            if len(matches) >= self.MAX_RESULTS:
                                pending.clear()
                                break
            except (OSError, PermissionError):
                continue

        elapsed = time.monotonic() - started
        lines = [f"{path} ({self._format_size(size)})" for path, size in matches]
        if lines:
            heading = f"Found {len(matches)} matching file(s) in {scope_label}:"
            if len(matches) >= self.MAX_RESULTS:
                lines.append(f"Results capped at {self.MAX_RESULTS} files.")
            return "\n".join([heading, *lines])
        capped = visited >= self.MAX_ENTRIES or elapsed >= self.MAX_SECONDS
        suffix = " The scan reached its time or entry limit." if capped else ""
        return f"No matching file names were found in {scope_label} after scanning {visited:,} entries.{suffix}"

    def _personal_roots(self) -> list[Path]:
        roots = [self._home]
        if self._workspace is not None:
            roots.append(self._workspace)
        one_drive = os.environ.get("OneDrive")
        if one_drive:
            roots.append(Path(one_drive))
        unique: list[Path] = []
        seen: set[str] = set()
        for root in roots:
            if not root.is_dir():
                continue
            key = os.path.normcase(str(root.resolve()))
            covered = False
            for prior in unique:
                try:
                    root.resolve().relative_to(prior.resolve())
                    covered = True
                    break
                except ValueError:
                    continue
            if key not in seen and not covered:
                unique.append(root)
                seen.add(key)
        return unique

    @staticmethod
    def _name_matches(filename: str, terms: list[str]) -> bool:
        stem = Path(filename).stem.casefold()
        return all(term in stem for term in terms)

    @staticmethod
    def _format_size(size: int) -> str:
        if size < 1_000_000:
            return f"{size:,} bytes"
        return f"{size / 1_000_000:.1f} MB"

    @staticmethod
    def _fixed_drive_roots() -> list[Path]:
        if os.name != "nt":
            return [Path("/")]
        try:
            import ctypes

            mask = ctypes.windll.kernel32.GetLogicalDrives()
            roots: list[Path] = []
            for index in range(26):
                if not mask & (1 << index):
                    continue
                root = f"{chr(65 + index)}:\\"
                if ctypes.windll.kernel32.GetDriveTypeW(root) == 3:  # DRIVE_FIXED
                    roots.append(Path(root))
            return roots
        except (AttributeError, OSError):
            return []
