"""App and browser tools never pass requests to a command shell."""

import unittest
from unittest.mock import patch

from tools.registry import _launch_app, _open_website, _open_windows_settings


class AppToolTests(unittest.TestCase):
    def test_spotify_opens_search_not_a_guessed_track(self) -> None:
        with patch("tools.registry.os.startfile", side_effect=OSError, create=True), \
             patch("tools.registry.webbrowser.open", return_value=True) as open_browser:
            result = _launch_app({"app_name": "spotify", "query": "Lonely"})
        self.assertIn("Choose the track", result)
        self.assertIn("search/Lonely", open_browser.call_args.args[0])

    def test_website_rejects_non_https_schemes(self) -> None:
        with self.assertRaisesRegex(ValueError, "HTTPS"):
            _open_website({"url": "file:///C:/Windows/win.ini"})

    def test_website_accepts_https_with_credentials_rejected(self) -> None:
        with patch("tools.registry.webbrowser.open", return_value=True):
            self.assertIn("example.com", _open_website({"url": "https://example.com/path"}))
        with self.assertRaisesRegex(ValueError, "credentials"):
            _open_website({"url": "https://user:secret@example.com/"})

    def test_windows_settings_accept_only_allowlisted_pages(self) -> None:
        with (
            patch("tools.registry.os.name", "nt"),
            patch("tools.registry.os.startfile", create=True) as startfile,
        ):
            result = _open_windows_settings({"page": "display"})
            self.assertIn("display", result)
            startfile.assert_called_once_with("ms-settings:display")
            with self.assertRaisesRegex(ValueError, "allowlist"):
                _open_windows_settings({"page": "ms-settings:arbitrary"})
        self.assertEqual(startfile.call_count, 1)

    def test_app_launcher_rejects_command_interpreters(self) -> None:
        for name in ("powershell.exe", "cmd.exe", "wscript.exe"):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "interpreters"):
                _launch_app({"app_name": name, "query": ""})

    def test_launches_only_executables_under_standard_install_roots(self) -> None:
        from pathlib import Path
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "Program Files"
            root.mkdir()
            executable = root / "example.exe"
            executable.write_bytes(b"not an executable")
            with (
                patch("tools.registry.os.name", "nt"),
                patch.dict("os.environ", {"ProgramFiles": str(root)}),
                patch("tools.registry.subprocess.Popen") as popen,
            ):
                result = _launch_app({"app_name": str(executable), "query": ""})
            self.assertIn("example", result)
            popen.assert_called_once_with([str(executable.resolve())], close_fds=True, shell=False)

            outside = Path(temp_dir) / "Downloads" / "untrusted.exe"
            outside.parent.mkdir()
            outside.write_bytes(b"not an executable")
            with (
                patch("tools.registry.os.name", "nt"),
                patch.dict("os.environ", {"ProgramFiles": str(root)}),
                patch("tools.registry.subprocess.Popen") as popen,
                self.assertRaisesRegex(ValueError, "limited"),
            ):
                _launch_app({"app_name": str(outside), "query": ""})
            popen.assert_not_called()

    def test_exact_uwp_app_name_launches_only_the_resolved_app_id(self) -> None:
        with (
            patch("tools.registry.os.name", "nt"),
            patch("tools.registry.shutil.which", return_value=None),
            patch("tools.registry._find_start_menu_shortcut", return_value=None),
            patch("tools.registry._find_uwp_app_id", return_value="Vendor.App_123!Main"),
            patch("tools.registry.subprocess.Popen") as popen,
        ):
            result = _launch_app({"app_name": "Example App", "query": ""})
        self.assertIn("UWP app", result)
        self.assertEqual(popen.call_args.args[0][-1], r"shell:AppsFolder\Vendor.App_123!Main")
        self.assertFalse(popen.call_args.kwargs["shell"])


if __name__ == "__main__":
    unittest.main()
