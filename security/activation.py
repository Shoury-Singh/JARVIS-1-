"""Windows account enrollment and owner-session checks for JARVIS activation."""

from __future__ import annotations

import ctypes
import hmac
import json
import os
import secrets
import hashlib
from ctypes import wintypes
from pathlib import Path
from typing import Callable


class ActivationError(RuntimeError):
    """Raised when the current Windows account cannot be verified safely."""


class _SidAndAttributes(ctypes.Structure):
    _fields_ = [("sid", wintypes.LPVOID), ("attributes", wintypes.DWORD)]


class _TokenUser(ctypes.Structure):
    _fields_ = [("user", _SidAndAttributes)]


def current_windows_sid() -> str:
    """Read the calling Windows process token SID without trusting env variables."""
    if os.name != "nt":
        raise ActivationError("Owner activation is available only on Windows.")

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    token = wintypes.HANDLE()
    token_query = 0x0008

    advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi32.OpenProcessToken.restype = wintypes.BOOL
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), token_query, ctypes.byref(token)):
        raise ActivationError("Windows could not open the current account token.")

    try:
        required = wintypes.DWORD()
        advapi32.GetTokenInformation.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
        ]
        advapi32.GetTokenInformation.restype = wintypes.BOOL
        # TokenUser is information class 1. The first call retrieves buffer size.
        advapi32.GetTokenInformation(token, 1, None, 0, ctypes.byref(required))
        if not required.value:
            raise ActivationError("Windows did not return the current account identity.")

        buffer = ctypes.create_string_buffer(required.value)
        if not advapi32.GetTokenInformation(token, 1, buffer, required, ctypes.byref(required)):
            raise ActivationError("Windows could not read the current account identity.")

        token_user = ctypes.cast(buffer, ctypes.POINTER(_TokenUser)).contents
        sid_text = wintypes.LPWSTR()
        advapi32.ConvertSidToStringSidW.argtypes = [wintypes.LPVOID, ctypes.POINTER(wintypes.LPWSTR)]
        advapi32.ConvertSidToStringSidW.restype = wintypes.BOOL
        if not advapi32.ConvertSidToStringSidW(token_user.user.sid, ctypes.byref(sid_text)):
            raise ActivationError("Windows could not convert the account identity to a stable SID.")
        try:
            return sid_text.value
        finally:
            kernel32.LocalFree.argtypes = [wintypes.LPVOID]
            kernel32.LocalFree.restype = wintypes.LPVOID
            kernel32.LocalFree(sid_text)
    finally:
        kernel32.CloseHandle(token)


class OwnerActivationGate:
    """Enroll one Windows account SID and require it for every app activation."""

    def __init__(self, owner_record: Path, identity_provider: Callable[[], str] | None = None) -> None:
        self._owner_record = owner_record
        self._identity_provider = identity_provider or current_windows_sid

    def is_enrolled(self) -> bool:
        return self._owner_record.is_file()

    def enroll_current_user(self) -> None:
        sid = self._identity_provider()
        self._owner_record.parent.mkdir(parents=True, exist_ok=True)
        payload = {"version": 1, "owner_sid": sid}
        try:
            with self._owner_record.open("x", encoding="utf-8") as stream:
                json.dump(payload, stream)
                stream.write("\n")
        except FileExistsError:
            if not self.is_current_owner():
                raise ActivationError("A different Windows account is already enrolled as the JARVIS owner.")

    def is_current_owner(self) -> bool:
        try:
            payload = json.loads(self._owner_record.read_text(encoding="utf-8"))
            owner_sid = payload.get("owner_sid")
            current_sid = self._identity_provider()
        except (OSError, ValueError, AttributeError, TypeError) as exc:
            raise ActivationError("The saved JARVIS owner record is unreadable or invalid.") from exc
        if not isinstance(owner_sid, str) or not owner_sid:
            raise ActivationError("The saved JARVIS owner record is invalid.")
        return hmac.compare_digest(owner_sid, current_sid)


class OwnerCodeGate:
    """Verify an owner-set numeric confirmation code using PBKDF2 hashes."""

    ITERATIONS = 600_000

    def __init__(self, record_path: Path) -> None:
        self._record_path = record_path

    def is_enrolled(self) -> bool:
        return self._record_path.is_file()

    def enroll(self, code: str) -> None:
        if not code.isascii() or not code.isdigit() or not 6 <= len(code) <= 12:
            raise ActivationError("The owner code must contain 6 to 12 digits.")
        if len(set(code)) == 1 or code in "01234567890123456789":
            raise ActivationError("Choose a less predictable owner code.")
        salt = secrets.token_bytes(16)
        digest = hashlib.pbkdf2_hmac("sha256", code.encode("utf-8"), salt, self.ITERATIONS)
        payload = {
            "version": 1,
            "algorithm": "pbkdf2_hmac_sha256",
            "iterations": self.ITERATIONS,
            "salt": salt.hex(),
            "digest": digest.hex(),
        }
        self._record_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with self._record_path.open("x", encoding="utf-8") as stream:
                json.dump(payload, stream)
                stream.write("\n")
        except FileExistsError as exc:
            raise ActivationError("An owner code is already enrolled; it cannot be replaced automatically.") from exc

    def verify(self, code: str) -> bool:
        try:
            payload = json.loads(self._record_path.read_text(encoding="utf-8"))
            if payload.get("algorithm") != "pbkdf2_hmac_sha256":
                raise ValueError("Unsupported owner-code hash.")
            iterations = int(payload["iterations"])
            if not 100_000 <= iterations <= 2_000_000:
                raise ValueError("Invalid owner-code hash settings.")
            salt = bytes.fromhex(payload["salt"])
            expected = bytes.fromhex(payload["digest"])
            actual = hashlib.pbkdf2_hmac("sha256", code.encode("utf-8"), salt, iterations)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise ActivationError("The saved owner-code record is unreadable or invalid.") from exc
        return hmac.compare_digest(expected, actual)
