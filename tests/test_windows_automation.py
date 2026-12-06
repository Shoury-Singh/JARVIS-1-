"""Tests for bounded, approval-gated Windows UI interactions."""

import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from tools.windows_automation import WindowsAutomation


class FakeControl:
    def __init__(self, name: str, control_type: str = "Button") -> None:
        self.name = name
        self.element_info = SimpleNamespace(control_type=control_type)

    def window_text(self) -> str:
        return self.name

    def is_visible(self) -> bool:
        return True

    def rectangle(self):
        return SimpleNamespace(left=10, top=20, right=30, bottom=40)


class FakeWindow:
    def __init__(self, title: str, controls: list[FakeControl]) -> None:
        self.title = title
        self.controls = controls

    def is_active(self) -> bool:
        return True

    def window_text(self) -> str:
        return self.title

    def descendants(self) -> list[FakeControl]:
        return self.controls


class WindowsAutomationTests(unittest.TestCase):
    def _stubs(self, window: FakeWindow):
        desktop = SimpleNamespace(windows=lambda **_kwargs: [window])
        pywinauto = SimpleNamespace(Desktop=lambda **_kwargs: desktop)
        pyautogui = SimpleNamespace(
            click=Mock(),
            size=Mock(return_value=(1920, 1080)),
            write=Mock(),
            press=Mock(),
        )
        patches = (
            patch("tools.windows_automation.os.name", "nt"),
            patch.dict(sys.modules, {"pywinauto": pywinauto, "pyautogui": pyautogui}),
        )
        return patches, pyautogui

    def test_inspection_reports_active_title_and_control_names(self) -> None:
        patches, _pyautogui = self._stubs(FakeWindow("Notes", [FakeControl("Search")]))
        with patches[0], patches[1]:
            result = WindowsAutomation().inspect_active_window({})
        self.assertIn("Active window: Notes", result)
        self.assertIn("- Search", result)

    def test_click_targets_exact_active_control(self) -> None:
        patches, pyautogui = self._stubs(FakeWindow("Notes", [FakeControl("Search")]))
        with patches[0], patches[1]:
            result = WindowsAutomation().click_control(
                {"window_title": "Notes", "control_name": "Search"}
            )
        self.assertIn("Clicked 'Search'", result)
        pyautogui.click.assert_called_once_with(x=20, y=30)

    def test_blocked_controls_and_ambiguous_names_are_not_clicked(self) -> None:
        for controls, name in (
            ([FakeControl("Send")], "Send"),
            ([FakeControl("Search"), FakeControl("Search")], "Search"),
        ):
            with self.subTest(name=name):
                patches, pyautogui = self._stubs(FakeWindow("Mail", controls))
                with patches[0], patches[1], self.assertRaises(ValueError):
                    WindowsAutomation().click_control(
                        {"window_title": "Mail", "control_name": name}
                    )
                pyautogui.click.assert_not_called()

    def test_typing_is_bounded_and_disabled_in_shell_windows(self) -> None:
        patches, pyautogui = self._stubs(FakeWindow("Notes", []))
        with patches[0], patches[1]:
            WindowsAutomation().type_text({"window_title": "Notes", "text": "hello"})
        pyautogui.write.assert_called_once_with("hello", interval=0.01)

        patches, pyautogui = self._stubs(FakeWindow("Windows PowerShell", []))
        with patches[0], patches[1]:
            with self.assertRaisesRegex(ValueError, "command-line"):
                WindowsAutomation().type_text(
                    {"window_title": "Windows PowerShell", "text": "Get-Process"}
                )
        pyautogui.write.assert_not_called()

    def test_navigation_keys_exclude_enter_and_delete(self) -> None:
        patches, pyautogui = self._stubs(FakeWindow("Notes", []))
        with patches[0], patches[1]:
            with self.assertRaisesRegex(ValueError, "navigation key"):
                WindowsAutomation().press_navigation_key(
                    {"window_title": "Notes", "key": "enter"}
                )
        pyautogui.press.assert_not_called()

    def test_typing_rejects_a_changed_active_window(self) -> None:
        patches, pyautogui = self._stubs(FakeWindow("Other", []))
        with patches[0], patches[1]:
            with self.assertRaisesRegex(ValueError, "active window changed"):
                WindowsAutomation().type_text({"window_title": "Notes", "text": "hello"})
        pyautogui.write.assert_not_called()

    def test_click_rejects_active_window_change(self) -> None:
        patches, pyautogui = self._stubs(FakeWindow("Other", [FakeControl("Search")]))
        with patches[0], patches[1]:
            with self.assertRaisesRegex(ValueError, "active window changed"):
                WindowsAutomation().click_control(
                    {"window_title": "Notes", "control_name": "Search"}
                )
        pyautogui.click.assert_not_called()


if __name__ == "__main__":
    unittest.main()
