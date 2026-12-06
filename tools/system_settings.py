"""Allowlisted Windows appearance, volume, and display-brightness controls."""

from __future__ import annotations

import ctypes
import os
from collections.abc import Mapping


class SystemSettings:
    ALLOWED_SETTINGS = frozenset({"theme", "volume", "mute", "brightness"})

    def get(self, arguments: Mapping[str, object]) -> str:
        setting = self._setting(arguments)
        if setting == "theme":
            value = _get_theme()
        elif setting == "volume":
            value = f"{_get_volume()}%"
        elif setting == "mute":
            value = "on" if _get_mute() else "off"
        else:
            value = f"{_get_brightness()}%"
        return f"Current {setting}: {value}."

    def set(self, arguments: Mapping[str, object]) -> str:
        setting = self._setting(arguments)
        raw_value = arguments.get("value")
        if not isinstance(raw_value, str):
            raise TypeError("The setting value must be text.")
        value = raw_value.strip().casefold()
        if setting == "theme":
            if value not in {"dark", "light"}:
                raise ValueError("Theme must be 'dark' or 'light'.")
            _set_theme(value)
            return f"Windows appearance set to {value}."
        if setting == "mute":
            if value not in {"on", "off"}:
                raise ValueError("Mute must be 'on' or 'off'.")
            _set_mute(value == "on")
            return f"System mute set to {value}."
        if setting in {"volume", "brightness"}:
            try:
                amount = int(value.rstrip("%"))
            except ValueError as exc:
                raise ValueError(
                    f"{setting.title()} must be a whole-number percentage from 0 to 100."
                ) from exc
            if not 0 <= amount <= 100:
                raise ValueError(f"{setting.title()} must be between 0 and 100 percent.")
            if setting == "volume":
                _set_volume(amount)
            else:
                _set_brightness(amount)
            return f"System {setting} set to {amount}%."
        raise ValueError("That system setting is not supported.")

    @classmethod
    def _setting(cls, arguments: Mapping[str, object]) -> str:
        value = arguments.get("setting")
        if not isinstance(value, str) or value.strip().casefold() not in cls.ALLOWED_SETTINGS:
            raise ValueError("Choose one of: theme, volume, mute, brightness.")
        return value.strip().casefold()


def _require_windows() -> None:
    if os.name != "nt":
        raise OSError("Windows system settings are available only on Windows.")


def _get_theme() -> str:
    _require_windows()
    import winreg

    key_path = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
        apps, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
        system, _ = winreg.QueryValueEx(key, "SystemUsesLightTheme")
    if apps == system:
        return "light" if apps else "dark"
    return "mixed"


def _set_theme(theme: str) -> None:
    _require_windows()
    import winreg

    key_path = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
    light = 1 if theme == "light" else 0
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, "AppsUseLightTheme", 0, winreg.REG_DWORD, light)
        winreg.SetValueEx(key, "SystemUsesLightTheme", 0, winreg.REG_DWORD, light)
    hwnd_broadcast = 0xFFFF
    wm_settingchange = 0x001A
    result = ctypes.c_size_t()
    ctypes.windll.user32.SendMessageTimeoutW(
        hwnd_broadcast,
        wm_settingchange,
        0,
        "ImmersiveColorSet",
        0x0002,
        5_000,
        ctypes.byref(result),
    )


def _audio_endpoint():
    _require_windows()
    try:
        from pycaw.pycaw import AudioUtilities
    except ImportError as exc:
        raise ValueError(
            'Audio controls need optional dependencies. Install with: '
            '.\\.venv\\Scripts\\python.exe -m pip install -e ".[system]"'
        ) from exc
    return AudioUtilities.GetSpeakers().EndpointVolume


def _get_volume() -> int:
    return round(_audio_endpoint().GetMasterVolumeLevelScalar() * 100)


def _set_volume(value: int) -> None:
    _audio_endpoint().SetMasterVolumeLevelScalar(value / 100, None)


def _get_mute() -> bool:
    return bool(_audio_endpoint().GetMute())


def _set_mute(value: bool) -> None:
    _audio_endpoint().SetMute(value, None)


def _get_brightness() -> int:
    _require_windows()
    try:
        import screen_brightness_control as sbc
    except ImportError as exc:
        raise ValueError(
            "Brightness controls need optional dependencies. "
            'Install with: .\\.venv\\Scripts\\python.exe -m pip install -e ".[system]"'
        ) from exc
    values = sbc.get_brightness()
    if not values:
        raise ValueError("Windows did not report a controllable display brightness.")
    return int(values[0])


def _set_brightness(value: int) -> None:
    _require_windows()
    try:
        import screen_brightness_control as sbc
    except ImportError as exc:
        raise ValueError(
            "Brightness controls need optional dependencies. "
            'Install with: .\\.venv\\Scripts\\python.exe -m pip install -e ".[system]"'
        ) from exc
    result = sbc.set_brightness(value)
    if result is None:
        raise ValueError("Windows did not confirm a display brightness change.")
