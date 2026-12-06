"""Approval-gated, named-control Windows UI inspection and interaction."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping


class WindowsAutomation:
    MAX_CONTROL_NAMES = 40
    MAX_TEXT_CHARS = 500
    CLICKABLE_TYPES = frozenset({"Button", "Hyperlink", "MenuItem", "TabItem"})
    BLOCKED_CONTROL_WORDS = frozenset(
        {
            "apply",
            "accept",
            "archive",
            "authorize",
            "buy",
            "cancel",
            "close",
            "clear",
            "confirm",
            "delete",
            "erase",
            "execute",
            "exit",
            "empty",
            "install",
            "ok",
            "pay",
            "post",
            "purchase",
            "publish",
            "remove",
            "reset",
            "restart",
            "revoke",
            "run",
            "save",
            "send",
            "share",
            "shutdown",
            "submit",
            "trash",
            "transfer",
            "uninstall",
            "yes",
        }
    )
    SHELL_WINDOW_MARKERS = ("powershell", "command prompt", "windows terminal", "cmd.exe")
    NAVIGATION_KEYS = frozenset(
        {"tab", "up", "down", "left", "right", "home", "end", "pageup", "pagedown"}
    )

    def inspect_active_window(self, _arguments: Mapping[str, object]) -> str:
        window = self._active_window()
        title = self._window_title(window)
        controls = self._control_names(window)
        lines = [f"Active window: {title or '(untitled)'}"]
        lines.extend(f"- {name}" for name in controls)
        if len(controls) == self.MAX_CONTROL_NAMES:
            lines.append(f"[Control list limited to {self.MAX_CONTROL_NAMES} items.]")
        if len(lines) == 1:
            lines.append("No accessible control names were found.")
        return "\n".join(lines)

    def click_control(self, arguments: Mapping[str, object]) -> str:
        expected_title = self._required_text(arguments, "window_title", limit=200)
        expected_name = self._required_text(arguments, "control_name", limit=200)
        window = self._active_window()
        title = self._window_title(window)
        if title.casefold() != expected_title.casefold():
            raise ValueError("The active window changed; inspect it again before clicking.")

        matches = []
        for control in window.descendants():
            info = control.element_info
            name = control.window_text().strip()
            if (
                info.control_type in self.CLICKABLE_TYPES
                and name.casefold() == expected_name.casefold()
                and control.is_visible()
            ):
                matches.append(control)
        if len(matches) != 1:
            raise ValueError("That exact visible control is not unique in the active window.")
        if self._is_blocked_control(expected_name):
            raise ValueError(
                "This control may perform a destructive or externally visible action and cannot "
                "be activated through generic UI automation."
            )

        rectangle = matches[0].rectangle()
        if rectangle.right <= rectangle.left or rectangle.bottom <= rectangle.top:
            raise ValueError("Windows did not report a usable control position.")
        try:
            import pyautogui
        except ImportError as exc:
            raise ValueError(
                'UI automation needs optional dependencies. Install with: '
                '.\\.venv\\Scripts\\python.exe -m pip install -e ".[desktop]"'
            ) from exc
        x = (rectangle.left + rectangle.right) // 2
        y = (rectangle.top + rectangle.bottom) // 2
        screen_width, screen_height = pyautogui.size()
        if not 0 <= x < screen_width or not 0 <= y < screen_height:
            raise ValueError("The control is outside the primary display; no click was sent.")
        pyautogui.click(x=x, y=y)
        return f"Clicked {expected_name!r} in the active window {title!r}."

    def type_text(self, arguments: Mapping[str, object]) -> str:
        expected_title = self._required_text(arguments, "window_title", limit=200)
        text = self._required_text(arguments, "text", limit=self.MAX_TEXT_CHARS)
        if any(not character.isprintable() for character in text) or not text.isascii():
            raise ValueError("Text entry accepts printable ASCII only, with no line breaks.")
        window = self._active_window()
        title = self._window_title(window)
        if title.casefold() != expected_title.casefold():
            raise ValueError("The active window changed; inspect it again before typing.")
        if any(marker in title.casefold() for marker in self.SHELL_WINDOW_MARKERS):
            raise ValueError(
                "Generic UI typing is disabled in command-line and PowerShell windows."
            )
        try:
            import pyautogui
        except ImportError as exc:
            raise ValueError(
                'UI automation needs optional dependencies. Install with: '
                '.\\.venv\\Scripts\\python.exe -m pip install -e ".[desktop]"'
            ) from exc
        pyautogui.write(text, interval=0.01)
        return f"Typed {len(text)} character(s) into the focused control in {title!r}."

    def press_navigation_key(self, arguments: Mapping[str, object]) -> str:
        expected_title = self._required_text(arguments, "window_title", limit=200)
        key = self._required_text(arguments, "key", limit=20).casefold()
        if key not in self.NAVIGATION_KEYS:
            raise ValueError(
                "Only navigation keys are allowed: tab, arrows, home, end, page-up, and page-down."
            )
        window = self._active_window()
        title = self._window_title(window)
        if title.casefold() != expected_title.casefold():
            raise ValueError("The active window changed; inspect it again before pressing a key.")
        try:
            import pyautogui
        except ImportError as exc:
            raise ValueError(
                'UI automation needs optional dependencies. Install with: '
                '.\\.venv\\Scripts\\python.exe -m pip install -e ".[desktop]"'
            ) from exc
        pyautogui.press(key)
        return f"Pressed the {key} navigation key in {title!r}."

    @staticmethod
    def _required_text(arguments: Mapping[str, object], name: str, *, limit: int) -> str:
        value = arguments.get(name)
        if not isinstance(value, str) or not value.strip() or len(value) > limit:
            raise ValueError(f"Provide {name} as non-empty text of at most {limit} characters.")
        return value.strip()

    @staticmethod
    def _require_windows() -> None:
        if os.name != "nt":
            raise OSError("Windows UI automation is available only on Windows.")

    def _active_window(self):
        self._require_windows()
        try:
            from pywinauto import Desktop
        except ImportError as exc:
            raise ValueError(
                'Windows UI inspection needs optional dependencies. Install with: '
                '.\\.venv\\Scripts\\python.exe -m pip install -e ".[desktop]"'
            ) from exc
        windows = Desktop(backend="uia").windows(visible_only=True)
        active = [window for window in windows if window.is_active()]
        if len(active) != 1:
            raise ValueError("Windows did not report one active application window.")
        return active[0]

    @staticmethod
    def _window_title(window) -> str:
        return window.window_text().strip()[:200]

    def _control_names(self, window) -> list[str]:
        names: list[str] = []
        for control in window.descendants():
            if not control.is_visible():
                continue
            name = control.window_text().strip()
            if name and name not in names:
                names.append(name[:160])
                if len(names) == self.MAX_CONTROL_NAMES:
                    break
        return names

    @classmethod
    def _is_blocked_control(cls, name: str) -> bool:
        words = set(re.findall(r"[a-z]+", name.casefold()))
        return bool(words & cls.BLOCKED_CONTROL_WORDS)
