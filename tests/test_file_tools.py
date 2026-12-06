"""Safety and behavior tests for workspace file operations."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tools.filesystem import WorkspaceFileTools


class WorkspaceFileToolsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.root = Path(self.temp_dir.name) / "workspace"
        self.files = WorkspaceFileTools(self.root)

    def test_create_read_move_and_delete_file(self) -> None:
        created = self.files.create_file({"path": "notes.txt", "content": "hello"})
        self.assertIn("Created notes.txt", created)
        self.assertEqual(self.files.read_file({"path": "notes.txt"}), "hello")

        moved = self.files.move_file({"source": "notes.txt", "destination": "renamed.txt"})
        self.assertIn("Moved notes.txt to renamed.txt", moved)
        self.assertFalse((self.root / "notes.txt").exists())
        self.assertEqual(self.files.read_file({"path": "renamed.txt"}), "hello")

        deleted = self.files.delete_file({"path": "renamed.txt"})
        self.assertIn("Deleted renamed.txt", deleted)
        self.assertFalse((self.root / "renamed.txt").exists())

    def test_does_not_overwrite_existing_file(self) -> None:
        self.files.create_file({"path": "notes.txt", "content": "original"})
        with self.assertRaisesRegex(ValueError, "will not overwrite"):
            self.files.create_file({"path": "notes.txt", "content": "replacement"})
        self.assertEqual(self.files.read_file({"path": "notes.txt"}), "original")

    def test_rejects_parent_traversal_and_absolute_paths(self) -> None:
        with self.assertRaisesRegex(ValueError, "traversal"):
            self.files.list_files({"path": "..\\outside"})
        absolute_path = str(Path(self.temp_dir.name) / "outside.txt")
        with self.assertRaises(ValueError):
            self.files.read_file({"path": absolute_path})

    def test_rejects_unsupported_binary_file(self) -> None:
        (self.root / "image.png").write_bytes(b"not text")
        with self.assertRaisesRegex(ValueError, "text files only"):
            self.files.read_file({"path": "image.png"})

    def test_searches_by_name(self) -> None:
        self.files.create_file({"path": "project-notes.md", "content": "one"})
        result = self.files.search_files({"query": "NOTES", "path": "."})
        self.assertIn("project-notes.md", result)


if __name__ == "__main__":
    unittest.main()
