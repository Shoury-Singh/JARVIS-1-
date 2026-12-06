"""Explicit, non-recursive file operations within the signed-in user's profile."""

from __future__ import annotations

from collections.abc import Mapping
import os
from pathlib import Path


class PersonalFileTools:
    """Manage individual ordinary files in the current user's non-hidden folders."""

    MAX_TEXT_BYTES = 1_000_000
    MAX_WRITE_BYTES = 1_000_000
    MAX_COPY_BYTES = 2_000_000_000
    MAX_LIST = 100
    REPARSE_POINT = 0x400
    BLOCKED_PARTS = frozenset({
        "appdata", "application data", "local settings", ".ssh", ".aws", ".azure",
        ".gnupg", ".codex", ".config", ".vscode", "$recycle.bin",
    })
    TEXT_EXTENSIONS = frozenset({
        ".txt", ".md", ".csv", ".json", ".py", ".yaml", ".yml", ".toml", ".ini", ".log",
    })

    def __init__(self, home: Path | None = None) -> None:
        self.home = (home or Path.home()).resolve(strict=True)

    def list_files(self, arguments: Mapping[str, object]) -> str:
        folder = self._path(arguments, "path", must_exist=True)
        if not folder.is_dir():
            raise ValueError("The requested personal path is not a folder.")
        try:
            entries = sorted(
                (item for item in folder.iterdir() if not item.name.startswith(".")
                 and not self._is_reparse(item)),
                key=lambda item: (not item.is_dir(), item.name.casefold()),
            )
        except OSError as exc:
            raise ValueError("JARVIS could not list that folder.") from exc
        if not entries:
            return "That personal folder is empty."
        shown = entries[: self.MAX_LIST]
        output = [f"{'[DIR] ' if item.is_dir() else '[FILE] '}{item.name}" for item in shown]
        if len(entries) > len(shown):
            output.append(f"Showing the first {self.MAX_LIST} entries.")
        return "\n".join(output)

    def read_file(self, arguments: Mapping[str, object]) -> str:
        path = self._path(arguments, "path", must_exist=True)
        if not path.is_file():
            raise ValueError("The requested personal path is not a file.")
        if path.suffix.casefold() not in self.TEXT_EXTENSIONS:
            raise ValueError("Personal text reading supports TXT, MD, CSV, JSON, PY, YAML, TOML, INI, and LOG files.")
        if path.stat().st_size > self.MAX_TEXT_BYTES:
            raise ValueError(f"Files larger than {self.MAX_TEXT_BYTES:,} bytes cannot be read into chat.")
        try:
            return path.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ValueError("That file is not valid UTF-8 text.") from exc

    def create_file(self, arguments: Mapping[str, object]) -> str:
        path = self._path(arguments, "path", must_exist=False)
        content = self._argument(arguments, "content")
        if len(content.encode("utf-8")) > self.MAX_WRITE_BYTES:
            raise ValueError(f"New content exceeds the {self.MAX_WRITE_BYTES:,}-byte limit.")
        try:
            with path.open("x", encoding="utf-8", newline="\n") as stream:
                stream.write(content)
        except FileExistsError as exc:
            raise ValueError("A file already exists there. JARVIS will not overwrite it.") from exc
        except OSError as exc:
            raise ValueError("JARVIS could not create the file. Check that the folder is writable.") from exc
        return f"Created personal file: {path}"

    def copy_file(self, arguments: Mapping[str, object]) -> str:
        source = self._path(arguments, "source", must_exist=True)
        destination = self._path(arguments, "destination", must_exist=False)
        if not source.is_file():
            raise ValueError("Only individual files can be copied.")
        size = source.stat().st_size
        if size > self.MAX_COPY_BYTES:
            raise ValueError("Files larger than 2 GB cannot be copied by this tool.")
        try:
            with source.open("rb") as incoming, destination.open("xb") as outgoing:
                copied = 0
                while block := incoming.read(1024 * 1024):
                    copied += len(block)
                    if copied > self.MAX_COPY_BYTES:
                        raise ValueError("Files larger than 2 GB cannot be copied by this tool.")
                    outgoing.write(block)
        except FileExistsError as exc:
            raise ValueError("The destination already exists. JARVIS will not overwrite it.") from exc
        except ValueError:
            try:
                destination.unlink(missing_ok=True)
            except OSError:
                pass
            raise
        except OSError as exc:
            try:
                destination.unlink(missing_ok=True)
            except OSError:
                pass
            raise ValueError("JARVIS could not copy that file.") from exc
        return f"Copied {source} to {destination}."

    def move_file(self, arguments: Mapping[str, object]) -> str:
        source = self._path(arguments, "source", must_exist=True)
        destination = self._path(arguments, "destination", must_exist=False)
        if not source.is_file():
            raise ValueError("Only individual files can be moved or renamed.")
        if destination.exists():
            raise ValueError("The destination already exists. JARVIS will not overwrite it.")
        try:
            source.rename(destination)
        except OSError as exc:
            raise ValueError("JARVIS could not move the file. It must stay on the same drive.") from exc
        return f"Moved {source} to {destination}."

    def delete_file(self, arguments: Mapping[str, object]) -> str:
        path = self._path(arguments, "path", must_exist=True)
        if not path.is_file():
            raise ValueError("This action deletes one file only; folders are never removed.")
        try:
            path.unlink()
        except OSError as exc:
            raise ValueError("Windows could not delete that file. It may be open or read-only.") from exc
        return f"Deleted personal file: {path}"

    def _path(self, arguments: Mapping[str, object], key: str, *, must_exist: bool) -> Path:
        raw = self._argument(arguments, key).strip()
        if not raw or "\x00" in raw:
            raise ValueError("Give JARVIS a valid path inside your user profile.")
        candidate = Path(raw).expanduser()
        if not candidate.is_absolute():
            candidate = self.home / candidate
        # Reject hidden and credential/configuration folders before resolving links.
        try:
            lexical = Path(os.path.abspath(candidate))
            lexical.relative_to(self.home)
        except (OSError, ValueError) as exc:
            raise ValueError("Personal file actions are limited to paths inside your Windows user profile.") from exc
        parts = lexical.relative_to(self.home).parts
        if any(part.startswith(".") or part.casefold() in self.BLOCKED_PARTS for part in parts):
            raise ValueError("JARVIS cannot modify hidden, credential, or application-configuration folders.")
        self._reject_reparse_components(lexical, include_leaf=must_exist)
        try:
            if must_exist:
                resolved = lexical.resolve(strict=True)
                if not resolved.is_relative_to(self.home):
                    raise ValueError("That path resolves outside your profile.")
                return resolved
            parent = lexical.parent.resolve(strict=True)
            if not parent.is_relative_to(self.home) or not parent.is_dir():
                raise ValueError("The parent folder must already exist in your profile.")
            resolved = parent / lexical.name
            if resolved.exists():
                raise ValueError("The destination already exists.")
            return resolved
        except ValueError:
            raise
        except (OSError, RuntimeError) as exc:
            raise ValueError("JARVIS could not safely resolve that personal path.") from exc

    def _reject_reparse_components(self, path: Path, *, include_leaf: bool) -> None:
        relative = path.relative_to(self.home)
        current = self.home
        if self._is_reparse(current):
            raise ValueError("The user profile root is a reparse point; file operations are disabled.")
        parts = relative.parts if include_leaf else relative.parts[:-1]
        for part in parts:
            current = current / part
            if current.is_symlink() or self._is_reparse(current):
                raise ValueError("JARVIS does not modify symbolic links or Windows reparse points.")
        if not include_leaf and (path.is_symlink() or (path.exists() and self._is_reparse(path))):
            raise ValueError("JARVIS does not replace symbolic links or Windows reparse points.")

    def _is_reparse(self, path: Path) -> bool:
        try:
            return bool(getattr(path.lstat(), "st_file_attributes", 0) & self.REPARSE_POINT)
        except OSError:
            return True

    @staticmethod
    def _argument(arguments: Mapping[str, object], name: str) -> str:
        value = arguments[name]
        if not isinstance(value, str):
            raise TypeError(f"Tool argument '{name}' must be text.")
        return value
