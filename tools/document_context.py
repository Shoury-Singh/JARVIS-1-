"""Read user-selected documents into bounded, one-request conversation context."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from tools.pdf_tools import PdfTools
from tools.word_tools import WordTools


class DocumentContext:
    """Extract small, supported documents without changing their contents."""

    MAX_FILES = 5
    MAX_FILE_BYTES = 5_000_000
    MAX_CONTEXT_CHARS = 16_000
    TEXT_EXTENSIONS = frozenset({
        ".txt", ".md", ".csv", ".json", ".py", ".yaml", ".yml", ".toml", ".ini", ".log",
    })
    SUPPORTED_EXTENSIONS = TEXT_EXTENSIONS | {".pdf", ".docx"}

    def read(self, file_paths: Sequence[str | Path]) -> tuple[str, tuple[str, ...]]:
        if not file_paths or len(file_paths) > self.MAX_FILES:
            raise ValueError(f"Choose between 1 and {self.MAX_FILES} files.")

        prepared: list[tuple[Path, str]] = []
        for raw_path in file_paths:
            selected = Path(raw_path).expanduser()
            if selected.is_symlink():
                raise ValueError("Symbolic links cannot be attached as documents.")
            path = selected.resolve(strict=True)
            if not path.is_file():
                raise ValueError(f"That selection is not a file: {selected.name}")
            suffix = path.suffix.casefold()
            if suffix not in self.SUPPORTED_EXTENSIONS:
                raise ValueError(
                    f"Unsupported file type: {path.name}. Choose UTF-8 text, PDF, or DOCX files."
                )
            if path.stat().st_size > self.MAX_FILE_BYTES:
                raise ValueError(f"{path.name} exceeds the 5 MB per-file limit.")
            prepared.append((path, suffix))

        sections: list[str] = []
        names = [path.name for path, _suffix in prepared]
        remaining = self.MAX_CONTEXT_CHARS
        for path, suffix in prepared:
            content = self._extract(path, suffix)
            if not content.strip():
                content = "[No extractable text found.]"
            prefix = f"\n--- {path.name} ---\n"
            separator = "\n" if sections else ""
            omission = "[Additional file content omitted at the 16,000-character limit.]"
            available = remaining - len(separator) - len(prefix)
            if available <= len(omission):
                marker = "[Omitted]"
                if remaining > len(separator):
                    sections.append(separator + marker[: remaining - len(separator)])
                break
            if len(content) > available:
                included = content[: max(0, available - len(omission))]
                section = separator + prefix + included + omission
                sections.append(section)
                break
            section = separator + prefix + content
            sections.append(section)
            remaining -= len(section)

        return "".join(sections), tuple(names)

    @staticmethod
    def _extract(path: Path, suffix: str) -> str:
        if suffix in DocumentContext.TEXT_EXTENSIONS:
            try:
                return path.read_text(encoding="utf-8-sig")
            except UnicodeDecodeError as exc:
                raise ValueError(f"{path.name} is not valid UTF-8 text.") from exc
        if suffix == ".pdf":
            return PdfTools(path.parent).extract({"path": str(path)})
        if suffix == ".docx":
            return WordTools(path.parent).extract({"path": str(path)})
        raise ValueError(f"Unsupported file type: {path.name}.")
