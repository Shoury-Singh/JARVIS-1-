"""Read-only computer search covers user folders while skipping system/cache files."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tools.computer_search import ComputerFileSearch


class ComputerFileSearchTests(unittest.TestCase):
    def test_personal_scope_finds_whatsapp_image_in_downloads_by_name(self) -> None:
        with TemporaryDirectory() as temp_dir:
            home = Path(temp_dir) / "User"
            downloads = home / "Downloads"
            downloads.mkdir(parents=True)
            image = downloads / "WhatsApp Image 2026-12-03 at 11.05.32 PM.jpg"
            image.write_bytes(b"fake image bytes")
            (home / "AppData" / "Local").mkdir(parents=True)
            (home / "AppData" / "Local" / image.name).write_bytes(b"ignored cache copy")
            search = ComputerFileSearch(home=home)

            result = search.search(
                {
                    "query": "WhatsApp Image 2026-12-03 at 11.05.32 PM",
                    "scope": "personal",
                }
            )
            self.assertIn(str(image).casefold(), result.casefold())
            self.assertEqual(result.count(".jpg"), 1)
            self.assertNotIn("ignored cache copy", result)

    def test_computer_scope_searches_provided_drive_and_skips_system_roots(self) -> None:
        with TemporaryDirectory() as temp_dir:
            drive = Path(temp_dir) / "C"
            data = drive / "Users" / "Person" / "Documents"
            data.mkdir(parents=True)
            match = data / "trip-plans.txt"
            match.write_text("private contents are not read", encoding="utf-8")
            blocked = drive / "Windows"
            blocked.mkdir()
            (blocked / "trip-plans.txt").write_text("system file", encoding="utf-8")
            search = ComputerFileSearch(
                home=drive / "Users" / "Person",
                drive_roots=lambda: [drive],
            )

            result = search.search({"query": "trip plans", "scope": "computer"})
            self.assertIn(str(match).casefold(), result.casefold())
            self.assertNotIn(str(blocked).casefold(), result.casefold())
            self.assertNotIn("private contents are not read", result)

    def test_rejects_unknown_search_scope(self) -> None:
        with TemporaryDirectory() as temp_dir:
            search = ComputerFileSearch(home=Path(temp_dir))
            with self.assertRaisesRegex(ValueError, "scope"):
                search.search({"query": "photo", "scope": "network"})


if __name__ == "__main__":
    unittest.main()
