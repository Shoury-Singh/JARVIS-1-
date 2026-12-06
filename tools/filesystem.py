"""Bounded file operations confined to JARVIS' dedicated workspace."""

from __future__ import annotations

from collections.abc import Mapping
from itertools import islice
from pathlib import Path, PureWindowsPath


class WorkspaceFileTools:
    """Read and manage files beneath one configured workspace directory."""

    MAX_TEXT_BYTES = 1_000_000
    MAX_WRITE_BYTES = 16_000
    MAX_SEARCH_ENTRIES = 10_000
    MAX_RESULTS = 100
    TEXT_EXTENSIONS = frozenset(
        {".txt", ".md", ".csv", ".json", ".py", ".yaml", ".yml", ".toml", ".ini", ".log"}
    )

    def __init__(self, workspace_root: Path) -> None:
        self._root = workspace_root.resolve()
        self._root.mkdir(parents=True, exist_ok=True)

    @property
    def root(self) -> Path:
        return self._root

    def list_files(self, arguments: Mapping[str, object]) -> str:
        directory = self._directory(arguments["path"])
        entries = sorted(
            (entry for entry in islice(directory.iterdir(), self.MAX_SEARCH_ENTRIES + 1)
             if not entry.name.startswith(".")),
            key=lambda entry: (not entry.is_dir(), entry.name.casefold()),
        )
        if not entries:
            return "That folder is empty."
        shown = entries[: self.MAX_RESULTS]
        lines = [f"{'[DIR] ' if entry.is_dir() else '[FILE]'}{entry.name}" for entry in shown]
        if len(entries) > len(shown):
            lines.append(f"Showing {len(shown)} entries; folder listing is capped for safety.")
        return "\n".join(lines)

    def search_files(self, arguments: Mapping[str, object]) -> str:
        query = self._text_argument(arguments, "query").casefold()
        if not query.strip():
            raise ValueError("Search text cannot be empty.")
        start = self._directory(arguments["path"])
        pending = [start]
        matches: list[str] = []
        scanned = 0

        while pending and scanned < self.MAX_SEARCH_ENTRIES and len(matches) < self.MAX_RESULTS:
            current = pending.pop()
            try:
                entries = islice(current.iterdir(), self.MAX_SEARCH_ENTRIES - scanned)
            except OSError:
                continue
            for entry in entries:
                scanned += 1
                if entry.name.startswith(".") or entry.is_symlink():
                    continue
                if query in entry.name.casefold():
                    matches.append(entry.relative_to(self._root).as_posix())
                    if len(matches) >= self.MAX_RESULTS:
                        break
                if entry.is_dir():
                    pending.append(entry)
                if scanned >= self.MAX_SEARCH_ENTRIES:
                    break

        if not matches:
            suffix = " Search limit reached." if scanned >= self.MAX_SEARCH_ENTRIES else ""
            return "No matching file names were found." + suffix
        lines = matches
        if scanned >= self.MAX_SEARCH_ENTRIES:
            lines.append(f"Search stopped at the {self.MAX_SEARCH_ENTRIES:,}-entry safety limit.")
        elif pending or len(matches) >= self.MAX_RESULTS:
            lines.append(f"Results limited to {self.MAX_RESULTS} matches.")
        return "\n".join(lines)

    def read_file(self, arguments: Mapping[str, object]) -> str:
        path = self._resolve(arguments["path"], must_exist=True)
        if not path.is_file():
            raise ValueError("The requested path is not a file.")
        if path.suffix.casefold() not in self.TEXT_EXTENSIONS:
            raise ValueError("This version reads text files only (TXT, MD, CSV, JSON, PY, YAML, TOML, INI, LOG).")
        if path.stat().st_size > self.MAX_TEXT_BYTES:
            raise ValueError(f"The file is larger than the {self.MAX_TEXT_BYTES:,}-byte read limit.")
        try:
            return path.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ValueError("The file is not valid UTF-8 text.") from exc

    def create_file(self, arguments: Mapping[str, object]) -> str:
        path = self._resolve(arguments["path"], must_exist=False)
        content = self._text_argument(arguments, "content")
        encoded = content.encode("utf-8")
        if len(encoded) > self.MAX_WRITE_BYTES:
            raise ValueError(f"New file content exceeds the {self.MAX_WRITE_BYTES:,}-byte approval limit.")
        if not path.parent.is_dir():
            raise ValueError("The destination folder must already exist inside the JARVIS workspace.")
        try:
            with path.open("x", encoding="utf-8", newline="\n") as stream:
                stream.write(content)
        except FileExistsError as exc:
            raise ValueError("A file already exists at that path; this command will not overwrite it.") from exc
        return f"Created {self._display_path(path)}."

    def move_file(self, arguments: Mapping[str, object]) -> str:
        source = self._resolve(arguments["source"], must_exist=True)
        destination = self._resolve(arguments["destination"], must_exist=False)
        if not source.is_file():
            raise ValueError("Only individual files can be moved in this version.")
        if destination.exists():
            raise ValueError("The destination already exists; this command will not overwrite it.")
        if not destination.parent.is_dir():
            raise ValueError("The destination folder must already exist inside the JARVIS workspace.")
        source.rename(destination)
        return f"Moved {self._display_path(source)} to {self._display_path(destination)}."

    def delete_file(self, arguments: Mapping[str, object]) -> str:
        path = self._resolve(arguments["path"], must_exist=True)
        if not path.is_file():
            raise ValueError("Only individual files can be deleted in this version.")
        path.unlink()
        return f"Deleted {self._display_path(path)}."

    def _directory(self, value: object) -> Path:
        path = self._resolve(value, must_exist=True)
        if not path.is_dir():
            raise ValueError("The requested path is not a folder.")
        return path

    def _resolve(self, value: object, *, must_exist: bool) -> Path:
        relative = self._text_argument({"path": value}, "path").strip()
        if not relative or "\x00" in relative or ":" in relative:
            raise ValueError("Use a valid relative path inside the JARVIS workspace.")

        windows_path = PureWindowsPath(relative)
        if windows_path.is_absolute() or windows_path.drive or any(part == ".." for part in windows_path.parts):
            raise ValueError("Absolute paths and '..' path traversal are not allowed.")

        candidate = self._root.joinpath(*windows_path.parts)
        try:
            resolved = candidate.resolve(strict=must_exist)
            resolved.relative_to(self._root)
        except (OSError, RuntimeError, ValueError) as exc:
            raise ValueError("The path does not resolve to a location inside the JARVIS workspace.") from exc

        # Existing symbolic links are rejected even when they point back inside the workspace.
        current = candidate
        while current != self._root and current != current.parent:
            if current.is_symlink():
                raise ValueError("Symbolic links are not supported for file operations.")
            current = current.parent
        return resolved

    @staticmethod
    def _text_argument(arguments: Mapping[str, object], name: str) -> str:
        value = arguments[name]
        if not isinstance(value, str):
            raise TypeError(f"Tool argument '{name}' must be text.")
        return value

    def _display_path(self, path: Path) -> str:
        return path.relative_to(self._root).as_posix()
