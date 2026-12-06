"""Non-destructive Microsoft Word document operations for files in the user's profile."""

from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path


class WordTools:
    """Inspect and edit DOCX text while always writing a separate copy."""

    MAX_FILE_BYTES = 100 * 1024 * 1024

    def __init__(self, home: Path | None = None) -> None:
        self.home = (home or Path.home()).resolve()

    def _input(self, raw: str) -> Path:
        path = Path(raw).expanduser().resolve(strict=True)
        if not path.is_relative_to(self.home):
            raise ValueError("Word documents must be inside your user profile.")
        if not path.is_file() or path.suffix.casefold() != ".docx":
            raise ValueError("The document must be an existing .docx file inside your user profile.")
        if path.stat().st_size > self.MAX_FILE_BYTES:
            raise ValueError("Word documents larger than 100 MB are not supported.")
        return path

    def _output(self, source: Path, suffix: str) -> Path:
        stem = re.sub(r"[^A-Za-z0-9._ -]", "_", source.stem)[:100]
        output = source.with_name(f"{stem}_{suffix}.docx")
        if output.exists():
            raise ValueError(f"Output already exists, so nothing was changed: {output}")
        return output

    @staticmethod
    def _module():
        try:
            from docx import Document
        except ImportError as exc:
            raise ValueError(
                'Word support is not installed. Run: '
                '.\\.venv\\Scripts\\python.exe -m pip install -e ".[documents]"'
            ) from exc
        return Document

    def info(self, args: dict[str, object]) -> str:
        Document = self._module()
        source = self._input(str(args["path"]))
        document = Document(source)
        paragraphs = [paragraph.text for paragraph in document.paragraphs if paragraph.text]
        return (
            f"{source}\nParagraphs: {len(document.paragraphs)}\n"
            f"Tables: {len(document.tables)}\nSections: {len(document.sections)}\n"
            f"Text preview:\n" + "\n".join(paragraphs[:20])
        )

    def extract(self, args: dict[str, object]) -> str:
        Document = self._module()
        source = self._input(str(args["path"]))
        document = Document(source)
        lines: list[str] = []
        for paragraph in document.paragraphs:
            if paragraph.text:
                lines.append(paragraph.text)
        for table in document.tables:
            for row in table.rows:
                lines.append(" | ".join(cell.text for cell in row.cells))
        text = "\n".join(lines)
        return text[:12000] if text else "No text was found in the Word document."

    def add_text(self, args: dict[str, object]) -> str:
        Document = self._module()
        source = self._input(str(args["path"]))
        text = str(args["text"]).strip()
        if not text or len(text) > 20_000:
            raise ValueError("Word text must contain 1 to 20,000 characters.")
        document = Document(source)
        document.add_paragraph(text)
        output = self._output(source, "edited")
        document.save(output)
        return f"Added text to a new Word copy: {output}"

    def replace_text(self, args: dict[str, object]) -> str:
        Document = self._module()
        source = self._input(str(args["path"]))
        old = str(args["old_text"])
        new = str(args["new_text"])
        if not old or len(old) > 20_000 or len(new) > 20_000:
            raise ValueError("Replacement text must use a non-empty old value and values up to 20,000 characters.")

        document = Document(source)
        replacements = 0
        replacements += self._replace_in_paragraphs(document.paragraphs, old, new)
        for table in document.tables:
            for row in table.rows:
                for cell in row.cells:
                    replacements += self._replace_in_paragraphs(cell.paragraphs, old, new)
        if replacements == 0:
            raise ValueError("The requested text was not found in the Word document.")
        output = self._output(source, "edited")
        document.save(output)
        return f"Replaced {replacements} text item(s) in a new Word copy: {output}"

    def remove_text(self, args: dict[str, object]) -> str:
        Document = self._module()
        source = self._input(str(args["path"]))
        text = str(args["text"])
        if not text or len(text) > 20_000:
            raise ValueError("Text to remove must contain 1 to 20,000 characters.")

        document = Document(source)
        removals = 0
        removals += self._replace_in_paragraphs(document.paragraphs, text, "")
        for table in document.tables:
            for row in table.rows:
                for cell in row.cells:
                    removals += self._replace_in_paragraphs(cell.paragraphs, text, "")
        if removals == 0:
            raise ValueError("The requested text was not found in the Word document.")
        output = self._output(source, "edited")
        document.save(output)
        return f"Removed {removals} text item(s) from a new Word copy: {output}"

    def create(self, args: dict[str, object]) -> str:
        Document = self._module()
        raw = str(args["path"]).strip()
        text = str(args["text"])
        if not raw or not raw.casefold().endswith(".docx"):
            raise ValueError("The new Word path must end with .docx.")
        if len(text) > 20_000:
            raise ValueError("Initial Word text cannot exceed 20,000 characters.")
        path = Path(raw).expanduser()
        if not path.is_absolute():
            path = self.home / path
        path = path.resolve(strict=False)
        if not path.is_relative_to(self.home):
            raise ValueError("New Word documents must be inside your user profile.")
        if path.exists():
            raise ValueError("The destination already exists; JARVIS will not overwrite it.")
        path.parent.mkdir(parents=True, exist_ok=True)
        document = Document()
        if text:
            document.add_paragraph(text)
        document.save(path)
        return f"Created Word document: {path}"

    @staticmethod
    def _replace_in_paragraphs(paragraphs: Iterable, old: str, new: str) -> int:
        replacements = 0
        for paragraph in paragraphs:
            if old not in paragraph.text:
                continue
            count = paragraph.text.count(old)
            if paragraph.runs:
                paragraph.runs[0].text = paragraph.text.replace(old, new)
                for run in paragraph.runs[1:]:
                    run.text = ""
            replacements += count
        return replacements
