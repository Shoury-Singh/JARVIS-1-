"""Spotify personal-library search and playback using OAuth PKCE."""

from __future__ import annotations

import base64
import ctypes
import hashlib
import json
import os
import secrets
import time
import webbrowser
from collections.abc import Callable, Mapping
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen


class SpotifyError(RuntimeError):
    """A safe Spotify connector error suitable for display in the JARVIS terminal."""


class TokenVault(Protocol):
    def store(self, refresh_token: str) -> None: ...

    def load(self) -> str | None: ...


class WindowsDpapiTokenVault:
    """Persist the Spotify refresh token encrypted for the current Windows user."""

    def __init__(self, token_file: Path) -> None:
        self._token_file = token_file

    def store(self, refresh_token: str) -> None:
        protected = self._dpapi(refresh_token.encode("utf-8"), protect=True)
        self._token_file.parent.mkdir(parents=True, exist_ok=True)
        temporary = self._token_file.with_suffix(".tmp")
        temporary.write_text(
            json.dumps({"version": 1, "refresh_token_dpapi": base64.b64encode(protected).decode("ascii")}),
            encoding="utf-8",
        )
        os.replace(temporary, self._token_file)

    def load(self) -> str | None:
        if not self._token_file.is_file():
            return None
        try:
            record = json.loads(self._token_file.read_text(encoding="utf-8"))
            protected = base64.b64decode(record["refresh_token_dpapi"], validate=True)
            return self._dpapi(protected, protect=False).decode("utf-8")
        except (OSError, KeyError, ValueError, TypeError, UnicodeDecodeError) as exc:
            raise SpotifyError("The saved Spotify authorization could not be decrypted. Reconnect Spotify.") from exc

    @staticmethod
    def _dpapi(value: bytes, *, protect: bool) -> bytes:
        if os.name != "nt":
            raise SpotifyError("Spotify token protection requires Windows DPAPI.")

        class DataBlob(ctypes.Structure):
            _fields_ = [("cbData", ctypes.c_ulong), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]

        source_buffer = ctypes.create_string_buffer(value)
        source = DataBlob(len(value), ctypes.cast(source_buffer, ctypes.POINTER(ctypes.c_ubyte)))
        entropy_value = b"JARVIS Spotify connector v1"
        entropy_buffer = ctypes.create_string_buffer(entropy_value)
        entropy = DataBlob(
            len(entropy_value),
            ctypes.cast(entropy_buffer, ctypes.POINTER(ctypes.c_ubyte)),
        )
        output = DataBlob()
        crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        if protect:
            function = crypt32.CryptProtectData
            function.argtypes = [
                ctypes.POINTER(DataBlob),
                ctypes.c_wchar_p,
                ctypes.POINTER(DataBlob),
                ctypes.c_void_p,
                ctypes.c_void_p,
                ctypes.c_ulong,
                ctypes.POINTER(DataBlob),
            ]
            function.restype = ctypes.c_int
            succeeded = function(ctypes.byref(source), "JARVIS Spotify token", ctypes.byref(entropy), None, None, 0, ctypes.byref(output))
        else:
            description = ctypes.c_wchar_p()
            function = crypt32.CryptUnprotectData
            function.argtypes = [
                ctypes.POINTER(DataBlob),
                ctypes.POINTER(ctypes.c_wchar_p),
                ctypes.POINTER(DataBlob),
                ctypes.c_void_p,
                ctypes.c_void_p,
                ctypes.c_ulong,
                ctypes.POINTER(DataBlob),
            ]
            function.restype = ctypes.c_int
            succeeded = function(ctypes.byref(source), ctypes.byref(description), ctypes.byref(entropy), None, None, 0, ctypes.byref(output))
        if not succeeded:
            raise SpotifyError("Windows could not protect the Spotify token for this account.")
        try:
            return ctypes.string_at(output.pbData, output.cbData)
        finally:
            kernel32.LocalFree.argtypes = [ctypes.c_void_p]
            kernel32.LocalFree.restype = ctypes.c_void_p
            kernel32.LocalFree(output.pbData)


JsonTransport = Callable[[Request, int], dict[str, Any]]


class SpotifyConnector:
    """Connect one user's Spotify account with narrowly requested scopes."""

    REDIRECT_URI = "http://127.0.0.1:8765/callback"
    SCOPES = "user-library-read user-modify-playback-state"
    MAX_TRACKS_TO_SCAN = 2_000
    MAX_MATCHES = 10

    def __init__(
        self,
        *,
        client_id: str | None,
        token_vault: TokenVault,
        browser_open: Callable[[str], bool] = webbrowser.open,
        transport: JsonTransport | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._client_id = (client_id or "").strip()
        self._vault = token_vault
        self._browser_open = browser_open
        self._transport = transport or self._http_json
        self._clock = clock
        self._access_token: str | None = None
        self._access_expires_at = 0.0
        self._last_saved_tracks: dict[str, tuple[str, str]] = {}

    def connect(self, _arguments: Mapping[str, object]) -> str:
        if not self._client_id:
            raise SpotifyError(
                "Set SPOTIFY_CLIENT_ID in the local .env file first. Create a Spotify Developer app and add "
                f"{self.REDIRECT_URI} to its Redirect URIs."
            )
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
        query = urlencode(
            {
                "client_id": self._client_id,
                "response_type": "code",
                "redirect_uri": self.REDIRECT_URI,
                "scope": self.SCOPES,
                "state": state,
                "code_challenge_method": "S256",
                "code_challenge": challenge,
            }
        )
        auth_url = "https://accounts.spotify.com/authorize?" + query
        try:
            with self._callback_server() as server:
                server.timeout = 1.0
                if not self._browser_open(auth_url):
                    raise SpotifyError("JARVIS couldn't open the Spotify sign-in page in your browser.")
                deadline = self._clock() + 180
                result: dict[str, str] = {}
                while self._clock() < deadline and "code" not in result and "error" not in result:
                    server.handle_request()
                    result = getattr(server, "oauth_result", {})
        except OSError as exc:
            raise SpotifyError("JARVIS couldn't start the local Spotify sign-in callback. Close other JARVIS sign-ins and retry.") from exc
        if result.get("state") != state:
            raise SpotifyError("Spotify sign-in state did not match; authorization was cancelled for safety.")
        if result.get("error"):
            raise SpotifyError("Spotify authorization was declined or failed.")
        if not result.get("code"):
            raise SpotifyError("Spotify sign-in timed out before authorization completed.")

        token = self._transport(
            Request(
                "https://accounts.spotify.com/api/token",
                data=urlencode(
                    {
                        "client_id": self._client_id,
                        "grant_type": "authorization_code",
                        "code": result["code"],
                        "redirect_uri": self.REDIRECT_URI,
                        "code_verifier": verifier,
                    }
                ).encode("ascii"),
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                method="POST",
            ),
            20,
        )
        refresh_token = token.get("refresh_token")
        if not isinstance(refresh_token, str) or not refresh_token:
            raise SpotifyError("Spotify did not issue a refresh token. Check the app configuration and granted scopes.")
        self._vault.store(refresh_token)
        access_token = token.get("access_token")
        if isinstance(access_token, str):
            self._access_token = access_token
            self._access_expires_at = self._clock() + int(token.get("expires_in", 3600)) - 60
        return "Spotify is connected. JARVIS can now search your saved tracks and request playback after confirmation."

    def search_saved_tracks(self, arguments: Mapping[str, object]) -> str:
        query = arguments.get("query")
        if not isinstance(query, str) or not query.strip():
            raise ValueError("Give a song title or artist to search in your Spotify Liked Songs.")
        terms = [part.casefold() for part in query.split() if part.strip()]
        matches: list[tuple[str, str, str]] = []
        self._last_saved_tracks.clear()
        offset = 0
        while offset < self.MAX_TRACKS_TO_SCAN and len(matches) < self.MAX_MATCHES:
            page = self._api("GET", f"/me/tracks?limit=50&offset={offset}")
            items = page.get("items", [])
            if not isinstance(items, list) or not items:
                break
            for item in items:
                track = item.get("track") if isinstance(item, dict) else None
                if not isinstance(track, dict):
                    continue
                name = str(track.get("name", ""))
                artists = track.get("artists", [])
                artist_names = ", ".join(
                    str(artist.get("name", "")) for artist in artists if isinstance(artist, dict)
                )
                uri = track.get("uri")
                if not isinstance(uri, str) or not uri.startswith("spotify:track:"):
                    continue
                searchable = f"{name} {artist_names}".casefold()
                if all(term in searchable for term in terms):
                    matches.append((name, artist_names, uri))
                    self._last_saved_tracks[uri] = (name, artist_names)
                    if len(matches) >= self.MAX_MATCHES:
                        break
            offset += len(items)
            if len(items) < 50 or offset >= int(page.get("total", 0)):
                break

        if not matches:
            return f"No saved Spotify track matched {query!r} in the first {self.MAX_TRACKS_TO_SCAN:,} saved tracks checked."
        lines = [f"{index}. {name} — {artist} [URI: {uri}]" for index, (name, artist, uri) in enumerate(matches, start=1)]
        suffix = " Ask which one if more than one result matches; do not guess." if len(matches) > 1 else ""
        return "Saved-track matches (Spotify results only):\n" + "\n".join(lines) + suffix

    def play_saved_track(self, arguments: Mapping[str, object]) -> str:
        uri = arguments.get("track_uri")
        if not isinstance(uri, str) or uri not in self._last_saved_tracks:
            raise SpotifyError("Search the user's saved tracks first; only a result from that search can be played.")
        name, artist = self._last_saved_tracks[uri]
        if arguments.get("track_title") != name or arguments.get("artist") != artist:
            raise SpotifyError("The selected title and artist must match the saved-track search result exactly.")
        self._api("PUT", "/me/player/play", body={"uris": [uri]})
        return f"Started Spotify playback for {name} by {artist}."

    def _api(self, method: str, path: str, *, body: dict[str, Any] | None = None) -> dict[str, Any]:
        access_token = self._get_access_token()
        request = Request(
            "https://api.spotify.com/v1" + path,
            data=json.dumps(body).encode("utf-8") if body is not None else None,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            method=method,
        )
        try:
            return self._transport(request, 20)
        except SpotifyError as exc:
            if "401" not in str(exc):
                raise
            self._access_token = None
            self._access_expires_at = 0
            retry = Request(
                "https://api.spotify.com/v1" + path,
                data=json.dumps(body).encode("utf-8") if body is not None else None,
                headers={
                    "Authorization": f"Bearer {self._get_access_token()}",
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
                method=method,
            )
            return self._transport(retry, 20)

    def _get_access_token(self) -> str:
        if self._access_token and self._clock() < self._access_expires_at:
            return self._access_token
        refresh_token = self._vault.load()
        if not refresh_token:
            raise SpotifyError("Spotify isn't connected yet. Ask JARVIS to connect your Spotify account.")
        response = self._transport(
            Request(
                "https://accounts.spotify.com/api/token",
                data=urlencode(
                    {
                        "client_id": self._client_id,
                        "grant_type": "refresh_token",
                        "refresh_token": refresh_token,
                    }
                ).encode("ascii"),
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                method="POST",
            ),
            20,
        )
        access_token = response.get("access_token")
        if not isinstance(access_token, str):
            raise SpotifyError("Spotify token refresh failed. Reconnect your account.")
        self._access_token = access_token
        self._access_expires_at = self._clock() + int(response.get("expires_in", 3600)) - 60
        updated_refresh = response.get("refresh_token")
        if isinstance(updated_refresh, str) and updated_refresh:
            self._vault.store(updated_refresh)
        return access_token

    @staticmethod
    def _callback_server() -> HTTPServer:
        class CallbackServer(HTTPServer):
            oauth_result: dict[str, str] = {}

        class CallbackHandler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                parsed = urlsplit(self.path)
                params = parse_qs(parsed.query)
                if parsed.path != "/callback":
                    self.send_error(404)
                    return
                self.server.oauth_result = {
                    key: values[0] for key, values in params.items() if values
                }
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(
                    b"<html><body><h2>Spotify connected</h2><p>You can close this tab and return to JARVIS.</p></body></html>"
                )

            def log_message(self, _format: str, *args: object) -> None:
                return

        server = CallbackServer(("127.0.0.1", 8765), CallbackHandler)
        server.oauth_result = {}
        return server

    @staticmethod
    def _http_json(request: Request, timeout: int) -> dict[str, Any]:
        try:
            with urlopen(request, timeout=timeout) as response:
                payload = response.read()
        except HTTPError as exc:
            details = ""
            try:
                parsed = json.loads(exc.read().decode("utf-8"))
                details = str(parsed.get("error", {}).get("message", ""))
            except (ValueError, AttributeError):
                pass
            if exc.code == 403 and request.full_url.startswith("https://api.spotify.com/v1/me/player/"):
                raise SpotifyError(
                    "Spotify playback was rejected. Playback control requires Spotify Premium and an active Spotify device."
                ) from exc
            raise SpotifyError(f"Spotify returned HTTP {exc.code}. {details}".strip()) from exc
        except URLError as exc:
            raise SpotifyError("JARVIS could not reach Spotify. Check your internet connection and retry.") from exc
        if not payload:
            return {}
        try:
            data = json.loads(payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise SpotifyError("Spotify returned an unreadable response.") from exc
        if not isinstance(data, dict):
            raise SpotifyError("Spotify returned an unexpected response format.")
        return data
