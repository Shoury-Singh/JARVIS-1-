"""Tests for guarded PDF and Word document editing tools."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from tools.pdf_tools import PdfTools
from tools.word_tools import WordTools


class DocumentToolsTests(unittest.TestCase):
    def test_word_create_add_replace_and_remove(self) -> None:
        with TemporaryDirectory() as temp_dir:
            tools = WordTools(Path(temp_dir))
            created = tools.create({"path": "report.docx", "text": "Original heading"})
            self.assertIn("Created Word document", created)

            source = Path(temp_dir) / "report.docx"
            added = tools.add_text({"path": str(source), "text": "Contract summary"})
            self.assertIn("Added text", added)
            edited = Path(temp_dir) / "report_edited.docx"
            replaced = tools.replace_text(
                {"path": str(edited), "old_text": "Contract", "new_text": "Project"}
            )
            self.assertIn("Replaced", replaced)
            replaced_file = Path(temp_dir) / "report_edited_edited.docx"
            removed = tools.remove_text(
                {"path": str(replaced_file), "text": "Project"}
            )
            self.assertIn("Removed", removed)
            final = tools.extract({"path": str(Path(temp_dir) / "report_edited_edited_edited.docx")})
            self.assertIn("summary", final.lower())

    def test_pdf_create_add_and_remove_selectable_text(self) -> None:
        with TemporaryDirectory() as temp_dir:
            home = Path(temp_dir)
            source = home / "invoice.pdf"
            try:
                from reportlab.pdfgen import canvas
            except ImportError:
                self.skipTest("reportlab is not installed")

            output = canvas.Canvas(str(source))
            output.drawString(72, 720, "Invoice Total: 500")
            output.save()

            tools = PdfTools(home)
            info = tools.info({"path": str(source)})
            self.assertIn("Pages: 1", info)
            extracted = tools.extract({"path": str(source)})
            self.assertIn("Invoice Total", extracted)

            added = tools.add_text(
                {"path": str(source), "page": "1", "text": "PAID",
                 "x": "72", "y": "680", "font_size": "14"}
            )
            self.assertIn("Added text", added)
            edited = home / "invoice_edited_p1.pdf"
            removed = tools.remove_text(
                {"path": str(edited), "page": "1", "text": "PAID"}
            )
            self.assertIn("Removed text", removed)

    def test_registry_registers_document_operations(self) -> None:
        from tools.filesystem import WorkspaceFileTools
        from tools.registry import build_default_registry

        with TemporaryDirectory() as temp_dir:
            registry = build_default_registry(WorkspaceFileTools(Path(temp_dir) / "workspace"))
            for name in (
                "pdf_add_text", "pdf_remove_text", "pdf_replace_text",
                "word_info", "word_create", "word_add_text",
                "word_replace_text", "word_remove_text",
            ):
                with self.subTest(name=name):
                    self.assertIn(name, registry.all())


if __name__ == "__main__":
    unittest.main()
