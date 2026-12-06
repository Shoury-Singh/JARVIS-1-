"""Local OAuth callback and Windows-protected token storage for connectors."""

from __future__ import annotations

import base64
import ctypes
import json
import os
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit


class OAuthError(RuntimeError):
    """A safe local OAuth or credential-storage failure."""


class WindowsTokenVault:
    """Store a connector token record encrypted to the signed-in Windows account."""

    def __init__(self, path: Path, service: str) -> None:
        self._path = path
        self._entropy = f"JARVIS {service} OAuth token v1".encode()

    def store(self, record: dict[str, Any]) -> None:
        encoded = json.dumps(record, ensure_ascii=False).encode("utf-8")
        protected = self._dpapi(encoded, protect=True)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self._path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps({"version": 1, "token_dpapi": base64.b64encode(protected).decode("ascii")}),
            encoding="utf-8",
        )
        os.replace(temporary, self._path)

    def load(self) -> dict[str, Any] | None:
        if not self._path.is_file():
            return None
        try:
            record = json.loads(self._path.read_text(encoding="utf-8"))
            protected = base64.b64decode(record["token_dpapi"], validate=True)
            decoded = json.loads(self._dpapi(protected, protect=False).decode("utf-8"))
            if not isinstance(decoded, dict):
                raise ValueError("Token record must be an object.")
            return decoded
        except (OSError, KeyError, ValueError, TypeError, UnicodeDecodeError) as exc:
            raise OAuthError(
                "Saved authorization could not be decrypted. Reconnect this service."
            ) from exc

    def _dpapi(self, value: bytes, *, protect: bool) -> bytes:
        if os.name != "nt":
            raise OAuthError("Account-bound token protection requires Windows DPAPI.")

        class DataBlob(ctypes.Structure):
            _fields_ = [("cbData", ctypes.c_ulong), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]

        source_buffer = ctypes.create_string_buffer(value)
        source = DataBlob(len(value), ctypes.cast(source_buffer, ctypes.POINTER(ctypes.c_ubyte)))
        entropy_buffer = ctypes.create_string_buffer(self._entropy)
        entropy = DataBlob(
            len(self._entropy),
            ctypes.cast(entropy_buffer, ctypes.POINTER(ctypes.c_ubyte)),
        )
        output = DataBlob()
        crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        if protect:
            function = crypt32.CryptProtectData
            function.argtypes = [
                ctypes.POINTER(DataBlob), ctypes.c_wchar_p, ctypes.POINTER(DataBlob),
                ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(DataBlob),
            ]
            function.restype = ctypes.c_int
            succeeded = function(
                ctypes.byref(source), "JARVIS connector token", ctypes.byref(entropy),
                None, None, 0, ctypes.byref(output),
            )
        else:
            description = ctypes.c_wchar_p()
            function = crypt32.CryptUnprotectData
            function.argtypes = [
                ctypes.POINTER(DataBlob), ctypes.POINTER(ctypes.c_wchar_p),
                ctypes.POINTER(DataBlob), ctypes.c_void_p, ctypes.c_void_p,
                ctypes.c_ulong, ctypes.POINTER(DataBlob),
            ]
            function.restype = ctypes.c_int
            succeeded = function(
                ctypes.byref(source), ctypes.byref(description), ctypes.byref(entropy),
                None, None, 0, ctypes.byref(output),
            )
        if not succeeded:
            raise OAuthError("Windows could not protect this connector token.")
        try:
            return ctypes.string_at(output.pbData, output.cbData)
        finally:
            kernel32.LocalFree.argtypes = [ctypes.c_void_p]
            kernel32.LocalFree.restype = ctypes.c_void_p
            kernel32.LocalFree(output.pbData)


def receive_oauth_callback(
    *,
    service: str,
    port: int,
    authorize_url: str,
    browser_open=webbrowser.open,
    clock=time.monotonic,
    timeout: int = 180,
) -> dict[str, str]:
    """Open one local OAuth callback and return its query parameters."""

    class CallbackServer(HTTPServer):
        oauth_result: dict[str, str]
        allow_reuse_address = True

    class CallbackHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            parsed = urlsplit(self.path)
            if parsed.path != "/callback":
                self.send_error(404)
                return
            self.server.oauth_result = {
                key: values[0] for key, values in parse_qs(parsed.query).items() if values
            }
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(
                f"<html><body><h2>{service} sign-in complete</h2>"
                "<p>You can close this tab and return to JARVIS.</p></body></html>".encode()
            )

        def log_message(self, _format: str, *args: object) -> None:
            return

    try:
        with CallbackServer(("127.0.0.1", port), CallbackHandler) as server:
            server.timeout = 1.0
            server.oauth_result = {}
            if not browser_open(authorize_url):
                raise OAuthError(f"JARVIS could not open the {service} sign-in page.")
            deadline = clock() + timeout
            while clock() < deadline and not server.oauth_result:
                server.handle_request()
            return server.oauth_result
    except OAuthError:
        raise
    except OSError as exc:
        raise OAuthError(
            f"Could not start the local {service} sign-in callback on port {port}."
        ) from exc
