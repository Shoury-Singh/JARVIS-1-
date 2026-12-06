"""Tests for bounded, explicitly approved clipboard and screen context helpers."""

import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from tools.screen_context import ClipboardContext, capture_screen_jpeg


class ScreenContextTests(unittest.TestCase):
    def test_screen_request_patterns_include_error_help(self) -> None:
        from desktop import JarvisDesktop

        self.assertTrue(JarvisDesktop._is_screen_question("fix the error on my screen"))

    def test_clipboard_text_is_limited(self) -> None:
        pyperclip = SimpleNamespace(paste=lambda: "x" * (ClipboardContext.MAX_CHARS + 10))
        with patch.dict(sys.modules, {"pyperclip": pyperclip}):
            result = ClipboardContext().read({})
        self.assertTrue(result.startswith("x" * ClipboardContext.MAX_CHARS))
        self.assertTrue(result.endswith("[Clipboard text truncated.]"))

    def test_empty_clipboard_is_reported_without_failure(self) -> None:
        with patch.dict(sys.modules, {"pyperclip": SimpleNamespace(paste=lambda: "")}):
            result = ClipboardContext().read({})
        self.assertIn("clipboard is empty", result)

    def test_screen_capture_uses_virtual_desktop_and_encodes_jpeg(self) -> None:
        screenshot = SimpleNamespace(size=(1920, 1080), rgb=b"pixels")
        image = SimpleNamespace(
            thumbnail=lambda size, resample: self.assertEqual(size, (1_600, 1_200)),
            save=lambda stream, **_kwargs: stream.write(b"jpeg-bytes"),
        )
        image_api = SimpleNamespace(
            frombytes=lambda mode, size, pixels: (
                self.assertEqual((mode, size, pixels), ("RGB", (1920, 1080), b"pixels"))
                or image
            ),
            Resampling=SimpleNamespace(LANCZOS=1),
        )

        class Capture:
            monitors = [{}, {"left": 0, "top": 0, "width": 1920, "height": 1080}]

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return None

            def grab(self, monitor):
                self.assert_monitor = monitor
                return screenshot

        capture = Capture()
        with patch.dict(
            sys.modules,
            {"mss": SimpleNamespace(mss=lambda: capture), "PIL": SimpleNamespace(Image=image_api)},
        ):
            result = capture_screen_jpeg()
        self.assertEqual(result, b"jpeg-bytes")
        self.assertIs(capture.assert_monitor, capture.monitors[0])


if __name__ == "__main__":
    unittest.main()
