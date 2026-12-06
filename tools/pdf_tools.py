"""Non-destructive PDF operations for files inside the current user's profile."""

from __future__ import annotations

import os
from pathlib import Path
import re
from io import BytesIO


class PdfTools:
    """Read profile PDFs and write new output copies without replacing originals."""

    def __init__(self, home: Path | None = None) -> None:
        self.home = (home or Path.home()).resolve()

    def _input(self, raw: str) -> Path:
        path = Path(raw).expanduser().resolve(strict=True)
        if not path.is_relative_to(self.home) or not path.is_file() or path.suffix.casefold() != ".pdf":
            raise ValueError("PDF inputs must be existing .pdf files inside your user profile.")
        if path.stat().st_size > 100 * 1024 * 1024:
            raise ValueError("PDFs larger than 100 MB are not supported.")
        return path

    @staticmethod
    def _module():
        try:
            from pypdf import PdfReader, PdfWriter
        except ImportError as exc:
            raise ValueError(
                'PDF support is not installed. Run: '
                '.\\.venv\\Scripts\\python.exe -m pip install -e ".[pdf]"'
            ) from exc
        return PdfReader, PdfWriter

    @staticmethod
    def _output(source: Path, suffix: str) -> Path:
        stem = re.sub(r"[^A-Za-z0-9._ -]", "_", source.stem)[:100]
        output = source.with_name(f"{stem}_{suffix}.pdf")
        if output.exists():
            raise ValueError(f"Output already exists, so nothing was changed: {output}")
        return output

    def info(self, args: dict[str, object]) -> str:
        reader, _ = self._module()
        source = self._input(str(args["path"]))
        doc = reader(source, strict=False)
        return f"{source}\nPages: {len(doc.pages)}\nMetadata: {dict(doc.metadata or {})}"

    def extract(self, args: dict[str, object]) -> str:
        reader, _ = self._module()
        source = self._input(str(args["path"]))
        doc = reader(source, strict=False)
        text = "\n\n".join(page.extract_text() or "" for page in doc.pages)
        return (text[:12000] or "No extractable text found. Scanned pages need OCR.")

    def rotate(self, args: dict[str, object]) -> str:
        reader, writer = self._module()
        source = self._input(str(args["path"]))
        angle = int(str(args["degrees"]))
        page_number = int(str(args["page"]))
        if angle not in {90, 180, 270}:
            raise ValueError("Rotation must be 90, 180, or 270 degrees clockwise.")
        doc = reader(source, strict=False)
        if not 1 <= page_number <= len(doc.pages):
            raise ValueError(f"Page must be between 1 and {len(doc.pages)}.")
        for index, page in enumerate(doc.pages, start=1):
            writer.add_page(page.rotate(angle) if index == page_number else page)
        output = self._output(source, f"rotated_p{page_number}")
        with output.open("xb") as stream:
            writer.write(stream)
        return f"Rotated page {page_number} by {angle} degrees. Saved a new copy to {output}"

    def merge(self, args: dict[str, object]) -> str:
        reader, writer = self._module()
        raw = str(args["paths"])
        paths = [self._input(value.strip()) for value in raw.split("|") if value.strip()]
        if not 2 <= len(paths) <= 10 or len(set(paths)) != len(paths):
            raise ValueError("Provide 2–10 different PDF paths separated by |.")
        for path in paths:
            for page in reader(path, strict=False).pages:
                writer.add_page(page)
        output = self._output(paths[0], "merged")
        with output.open("xb") as stream:
            writer.write(stream)
        return f"Merged {len(paths)} PDFs into a new file: {output}"

    def add_text(self, args: dict[str, object]) -> str:
        reader, writer_class = self._module()
        source = self._input(str(args["path"]))
        page_number = int(str(args["page"]))
        text = str(args["text"]).strip()
        x = float(str(args["x"]))
        y = float(str(args["y"]))
        font_size = float(str(args["font_size"]))
        if not text or len(text) > 5_000:
            raise ValueError("PDF text must contain 1 to 5,000 characters.")
        if not 1 <= page_number <= 999 or not 1 <= font_size <= 72:
            raise ValueError("Page must be valid and font size must be between 1 and 72.")
        if not 0 <= x <= 1000 or not 0 <= y <= 1000:
            raise ValueError("PDF coordinates must be between 0 and 1000 points.")
        try:
            from reportlab.pdfgen import canvas
        except ImportError as exc:
            raise ValueError(
                'PDF editing support is missing. Run: '
                '.\\.venv\\Scripts\\python.exe -m pip install -e ".[documents]"'
            ) from exc

        document = reader(source, strict=False)
        if not 1 <= page_number <= len(document.pages):
            raise ValueError(f"Page must be between 1 and {len(document.pages)}.")

        writer = writer_class(clone_from=str(source))
        page = writer.pages[page_number - 1]
        overlay_stream = BytesIO()
        overlay = canvas.Canvas(overlay_stream, pagesize=(float(page.mediabox.width), float(page.mediabox.height)))
        overlay.setFillColorRGB(0.05, 0.12, 0.18)
        overlay.setFont("Helvetica", font_size)
        overlay.drawString(x, y, text)
        overlay.save()
        overlay_stream.seek(0)
        overlay_page = reader(overlay_stream, strict=False).pages[0]
        page.merge_page(overlay_page)
        output = self._output(source, f"edited_p{page_number}")
        with output.open("xb") as stream:
            writer.write(stream)
        return f"Added text to page {page_number} and saved a new copy: {output}"

    def remove_text(self, args: dict[str, object]) -> str:
        return self._redact_or_replace(args, replacement=None)

    def replace_text(self, args: dict[str, object]) -> str:
        return self._redact_or_replace(args, replacement=str(args["replacement"]))

    def _redact_or_replace(self, args: dict[str, object], replacement: str | None) -> str:
        reader, writer_class = self._module()
        source = self._input(str(args["path"]))
        page_number = int(str(args["page"]))
        text = str(args["text"]).strip()
        if not text or len(text) > 5_000:
            raise ValueError("PDF text must contain 1 to 5,000 characters.")
        if replacement is not None and len(replacement) > 5_000:
            raise ValueError("Replacement text cannot exceed 5,000 characters.")
        document = reader(source, strict=False)
        if not 1 <= page_number <= len(document.pages):
            raise ValueError(f"Page must be between 1 and {len(document.pages)}.")

        writer = writer_class(clone_from=str(source))
        page = writer.pages[page_number - 1]
        rects: list[tuple[float, float, float, float]] = []

        def visitor(value: object, cm: object, tm: object, font: object, font_size: object) -> None:
            if not isinstance(value, str):
                return
            lower_value = value.casefold()
            lower_text = text.casefold()
            match_start = lower_value.find(lower_text)
            if match_start < 0:
                return
            matrix = tm if tm is not None else cm
            try:
                x = float(matrix[4])
                y = float(matrix[5])
                full_width = max(len(value) * float(font_size) * 0.5, 8.0)
                x_offset = full_width * (match_start / max(len(value), 1))
                width = full_width * (len(text) / max(len(value), 1))
                x += x_offset
                height = max(float(font_size) * 1.2, 8.0)
                rects.append((x, y - 1.0, x + width, y + height))
            except (TypeError, ValueError, IndexError):
                return

        page.extract_text(visitor_text=visitor)
        if not rects:
            raise ValueError("The exact text was not found in the selectable text on that PDF page.")

        try:
            from reportlab.pdfgen import canvas
        except ImportError as exc:
            raise ValueError(
                'PDF editing support is missing. Run: '
                '.\\.venv\\Scripts\\python.exe -m pip install -e ".[documents]"'
            ) from exc

        overlay_stream = BytesIO()
        overlay = canvas.Canvas(
            overlay_stream,
            pagesize=(float(page.mediabox.width), float(page.mediabox.height)),
        )
        overlay.setFillColorRGB(1, 1, 1)
        for x1, y1, x2, y2 in rects:
            overlay.rect(x1 - 1, y1 - 1, x2 - x1 + 2, y2 - y1 + 2, fill=1, stroke=0)
            if replacement:
                overlay.setFillColorRGB(0.05, 0.12, 0.18)
                overlay.setFont("Helvetica", min(12, max(6, (y2 - y1) * 0.65)))
                overlay.drawString(x1, y1 + 1, replacement[: max(1, int((x2 - x1) / 6))])
                overlay.setFillColorRGB(1, 1, 1)
        overlay.save()
        overlay_stream.seek(0)
        overlay_page = reader(overlay_stream, strict=False).pages[0]
        page.merge_page(overlay_page)

        verb = "Removed" if replacement is None else "Replaced"
        suffix = "removed" if replacement is None else "replaced"
        output = self._output(source, f"{suffix}_p{page_number}")
        with output.open("xb") as stream:
            writer.write(stream)
        return f"{verb} text on page {page_number} and saved a new copy: {output}"
