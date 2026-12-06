"""Guarded source-file edits inside the JARVIS project tree."""

from __future__ import annotations

import ast
import difflib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import uuid
from collections.abc import Mapping
from pathlib import Path, PureWindowsPath


def developer_mode_enabled() -> bool:
    """Return true only when the developer explicitly opts in for this process."""
    return os.environ.get("JARVIS_DEVELOPER_MODE", "").strip() == "1"


class ProjectFileTools:
    """Prepare tested patch files without changing live project sources."""

    MAX_BYTES = 64_000
    MAX_TEST_OUTPUT_CHARS = 5_000
    TEST_TIMEOUT_SECONDS = 300
    ALLOWED_SUFFIXES = frozenset({".py", ".md", ".toml", ".json"})
    ALLOWED_AREAS = frozenset({"core", "tools", "voice", "README.md"})
    BLOCKED_AREAS = frozenset({"security", "config", ".git", ".venv", "models", "logs"})
    TEST_COPY_EXCLUDES = frozenset({
        ".git", ".venv", "venv", "__pycache__", ".pytest_cache", ".ruff_cache",
        "logs", "models", "workspace",
    })
    PROTECTED_FILES = frozenset(
        {
            "core/brain.py",
            "core/conversation.py",
            "core/intent.py",
            "tools/filesystem.py",
            "tools/registry.py",
            "tools/project_editor.py",
        }
    )

    def __init__(self, project_root: Path, proposal_dir: Path | None = None) -> None:
        self._root = project_root.resolve()
        local_app_data = Path(
            os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")
        )
        self._proposal_dir = (
            proposal_dir or local_app_data / "JARVIS" / "proposals"
        ).resolve()
        try:
            self._proposal_dir.relative_to(self._root)
        except ValueError:
            pass
        else:
            raise ValueError("Patch proposals must be stored outside the live project tree.")

    def update_file(self, arguments: Mapping[str, object]) -> str:
        relative, target = self._resolve(arguments["path"])
        content = self._text(arguments["content"])
        if not content.endswith("\n"):
            content += "\n"
        encoded = content.encode("utf-8")
        if not encoded or len(encoded) > self.MAX_BYTES:
            raise ValueError(
                f"Project file content must be between 1 and {self.MAX_BYTES:,} UTF-8 bytes."
            )
        suffix = target.suffix.casefold()
        try:
            if suffix == ".py":
                ast.parse(content, filename=relative)
            elif suffix == ".json":
                json.loads(content)
            elif suffix == ".toml":
                tomllib.loads(content)
        except (SyntaxError, ValueError) as exc:
            raise ValueError(
                f"The proposed {suffix} file is not syntactically valid: {exc}"
            ) from exc
        if target.exists() and not target.is_file():
            raise ValueError("Only regular files can be updated.")
        if not target.parent.is_dir():
            raise ValueError(
                "The project folder must already exist; "
                "JARVIS will not create folders automatically."
            )
        original_bytes = target.read_bytes() if target.is_file() else None
        try:
            original = original_bytes.decode("utf-8") if original_bytes is not None else ""
        except UnicodeDecodeError as exc:
            raise ValueError("The existing project file is not valid UTF-8 text.") from exc

        with tempfile.TemporaryDirectory(prefix="jarvis-proposal-") as temporary_dir:
            test_root = Path(temporary_dir) / "project"
            shutil.copytree(self._root, test_root, ignore=self._ignore_test_copy)
            staged_target = test_root.joinpath(*relative.split("/"))
            staged_target.write_text(content, encoding="utf-8", newline="\n")
            test_output = self._run_tests(test_root)

        current_bytes = target.read_bytes() if target.is_file() else None
        if current_bytes != original_bytes:
            raise ValueError(
                "The live file changed while tests were running. "
                "No patch was saved; retry with the latest file."
            )

        diff = self._make_diff(relative, original, content, existed=original_bytes is not None)
        if not diff:
            return "The proposed content matches the live file. Tests passed; no patch was created."

        self._proposal_dir.mkdir(parents=True, exist_ok=True)
        patch_path = self._proposal_dir / f"jarvis-proposal-{uuid.uuid4().hex}.patch"
        with patch_path.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(diff)

        test_count = re.search(r"Ran\s+(\d+)\s+tests?\s+in", test_output)
        count = int(test_count.group(1)) if test_count else 0
        plural = "" if count == 1 else "s"
        test_summary = f"Automated unit tests passed ({count} test{plural})."
        shown_diff = diff
        if len(shown_diff) > 20_000:
            shown_diff = (
                shown_diff[:20_000]
                + "\n[Diff truncated; review the saved patch file in full.]"
            )
        return (
            f"{test_summary} No live source file was changed.\n"
            f"Patch saved outside the project: {patch_path}\n\n{shown_diff}"
        )

    @staticmethod
    def _make_diff(relative_path: str, old_content: str, new_content: str, *, existed: bool) -> str:
        return "".join(
            difflib.unified_diff(
                old_content.splitlines(keepends=True),
                new_content.splitlines(keepends=True),
                fromfile=f"a/{relative_path}" if existed else "/dev/null",
                tofile=f"b/{relative_path}",
            )
        )

    @classmethod
    def _ignore_test_copy(cls, directory: str, names: list[str]) -> set[str]:
        ignored = {
            name for name in names
            if name in cls.TEST_COPY_EXCLUDES
            or name == ".env"
            or name.startswith(".env.")
            or (Path(directory) / name).is_symlink()
        }
        return ignored

    def _run_tests(self, test_root: Path) -> str:
        if not (test_root / "tests").is_dir():
            raise ValueError("The project has no tests/ folder. No patch was saved.")
        test_home = test_root.parent / "test-home"
        test_home.mkdir()
        environment = {
            key: os.environ[key]
            for key in (
                "PATH",
                "PATHEXT",
                "SYSTEMROOT",
                "WINDIR",
                "TEMP",
                "TMP",
                "PROCESSOR_ARCHITECTURE",
            )
            if key in os.environ
        }
        environment.update(
            {
                "HOME": str(test_home),
                "USERPROFILE": str(test_home),
                "LOCALAPPDATA": str(test_home / "AppData" / "Local"),
                "APPDATA": str(test_home / "AppData" / "Roaming"),
                "PYTHONNOUSERSITE": "1",
                "PYTHONUTF8": "1",
            }
        )
        runner = (
            "import sys, unittest; "
            "sys.path.insert(0, '.'); "
            "suite = unittest.defaultTestLoader.discover('tests'); "
            "result = unittest.TextTestRunner(verbosity=2).run(suite); "
            "sys.exit(not result.wasSuccessful())"
        )
        try:
            result = subprocess.run(
                [sys.executable, "-I", "-c", runner],
                cwd=test_root,
                env=environment,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self.TEST_TIMEOUT_SECONDS,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise ValueError(
                f"Automated unit tests timed out after {self.TEST_TIMEOUT_SECONDS} seconds. "
                "No patch was saved and the live project was not changed."
            ) from exc
        except OSError as exc:
            raise ValueError(
                f"Automated unit tests could not start: {exc}. No patch was saved."
            ) from exc

        output = f"{result.stdout}\n{result.stderr}".strip()
        test_count = re.search(r"Ran\s+(\d+)\s+tests?\s+in", output)
        if result.returncode != 0:
            excerpt = output[-self.MAX_TEST_OUTPUT_CHARS :]
            raise ValueError(
                "Automated unit tests failed. No patch was saved "
                "and the live project was not changed.\n"
                + excerpt
            )
        if test_count is None or test_count.group(1) == "0":
            raise ValueError(
                "The unit test runner did not execute any tests. No patch was saved."
            )
        return output

    def _resolve(self, value: object) -> tuple[str, Path]:
        relative = self._text(value).strip().replace("\\", "/")
        windows_path = PureWindowsPath(relative)
        parts = Path(relative).parts
        if not relative or "\x00" in relative or windows_path.is_absolute() or windows_path.drive:
            raise ValueError("Use a relative file path inside an approved JARVIS feature folder.")
        if any(part in {".", ".."} for part in windows_path.parts):
            raise ValueError("Parent traversal and dot path components are not allowed.")
        normalized = "/".join(parts)
        first = parts[0].casefold() if parts else ""
        permitted = first in {"core", "tools", "voice"} or normalized.casefold() == "readme.md"
        if not permitted or first in self.BLOCKED_AREAS:
            raise ValueError("Project editing is limited to core/, tools/, voice/, and README.md.")
        if normalized.casefold() in self.PROTECTED_FILES:
            raise ValueError("This file enforces JARVIS permissions and cannot be self-edited.")
        if Path(normalized).suffix.casefold() not in self.ALLOWED_SUFFIXES:
            raise ValueError("Only Python, Markdown, TOML and JSON source files can be edited.")
        candidate = self._root.joinpath(*parts)
        current = candidate
        while current != self._root and current != current.parent:
            if current.is_symlink():
                raise ValueError("Symbolic links are not supported for project edits.")
            current = current.parent
        try:
            resolved = candidate.resolve(strict=False)
            resolved.relative_to(self._root)
        except (OSError, RuntimeError, ValueError) as exc:
            raise ValueError("The path does not resolve inside the JARVIS project.") from exc
        return normalized, resolved

    @staticmethod
    def _text(value: object) -> str:
        if not isinstance(value, str):
            raise TypeError("Project file arguments must be text.")
        return value
