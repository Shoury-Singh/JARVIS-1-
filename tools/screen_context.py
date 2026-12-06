"""Explicitly approved, bounded access to screen and clipboard context."""

from __future__ import annotations

from collections.abc import Mapping
from io import BytesIO


class ClipboardContext:
    MAX_CHARS = 4_000

    def read(self, _arguments: Mapping[str, object]) -> str:
        try:
            import pyperclip
        except ImportError as exc:
            raise ValueError(
                'Clipboard access needs optional dependencies. Install with: '
                '.\\.venv\\Scripts\\python.exe -m pip install -e ".[desktop]"'
            ) from exc

        text = pyperclip.paste()
        if not isinstance(text, str):
            raise ValueError("Windows did not return clipboard text.")
        if not text:
            return "The clipboard is empty or does not contain text."
        if len(text) > self.MAX_CHARS:
            return text[: self.MAX_CHARS] + "\n[Clipboard text truncated.]"
        return text


def capture_screen_jpeg() -> bytes:
    """Capture the virtual desktop once and return a bounded JPEG image."""
    try:
        import mss
        from PIL import Image
    except ImportError as exc:
        raise RuntimeError(
            'Screen capture needs optional dependencies. Install with: '
            '.\\.venv\\Scripts\\python.exe -m pip install -e ".[desktop]"'
        ) from exc

    with mss.mss() as capture:
        screenshot = capture.grab(capture.monitors[0])
    image = Image.frombytes("RGB", screenshot.size, screenshot.rgb)
    image.thumbnail((1_600, 1_200), Image.Resampling.LANCZOS)
    stream = BytesIO()
    image.save(stream, format="JPEG", quality=75, optimize=True)
    return stream.getvalue()
