"""Tests for bounded, read-only documents selected for one conversation turn."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from tools.document_context import DocumentContext


class DocumentContextTests(unittest.TestCase):
    def test_reads_supported_text_and_labels_selected_files(self) -> None:
        with TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "notes.md"
            path.write_text("Quarterly goals", encoding="utf-8")

            context, names = DocumentContext().read([path])

        self.assertIn("Quarterly goals", context)
        self.assertIn("notes.md", context)
        self.assertEqual(names, ("notes.md",))

    def test_rejects_unsupported_and_oversized_files(self) -> None:
        with TemporaryDirectory() as temp_dir:
            unsupported = Path(temp_dir) / "script.exe"
            unsupported.write_bytes(b"not supported")
            with self.assertRaisesRegex(ValueError, "Unsupported file type"):
                DocumentContext().read([unsupported])

            oversized = Path(temp_dir) / "notes.txt"
            oversized.write_bytes(b"x" * (DocumentContext.MAX_FILE_BYTES + 1))
            with self.assertRaisesRegex(ValueError, "5 MB"):
                DocumentContext().read([oversized])

    def test_limits_number_of_files_and_context_size(self) -> None:
        with TemporaryDirectory() as temp_dir:
            paths = []
            for index in range(DocumentContext.MAX_FILES + 1):
                path = Path(temp_dir) / f"{index}.txt"
                path.write_text("note", encoding="utf-8")
                paths.append(path)
            with self.assertRaisesRegex(ValueError, "between 1 and 5"):
                DocumentContext().read(paths)

            large_text = Path(temp_dir) / "large.txt"
            large_text.write_text("x" * (DocumentContext.MAX_CONTEXT_CHARS + 100), encoding="utf-8")
            context, _names = DocumentContext().read([large_text])

        self.assertLessEqual(len(context), DocumentContext.MAX_CONTEXT_CHARS)
        self.assertIn("Additional file content omitted", context)

    def test_extracts_pdf_and_word_text(self) -> None:
        try:
            from docx import Document
            from reportlab.pdfgen import canvas
        except ImportError:
            self.skipTest("PDF and Word extras are not installed")

        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            word_path = root / "notes.docx"
            document = Document()
            document.add_paragraph("Word attachment text")
            document.save(word_path)

            pdf_path = root / "report.pdf"
            pdf = canvas.Canvas(str(pdf_path))
            pdf.drawString(72, 720, "PDF attachment text")
            pdf.save()

            context, names = DocumentContext().read([word_path, pdf_path])

        self.assertIn("Word attachment text", context)
        self.assertIn("PDF attachment text", context)
        self.assertEqual(names, ("notes.docx", "report.pdf"))


if __name__ == "__main__":
    unittest.main()
