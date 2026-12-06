"""Narrow Gmail search, reading, draft, and explicitly approved send operations."""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
import webbrowser
from collections.abc import Callable, Mapping
from email.message import EmailMessage
from email.utils import getaddresses
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from integrations.oauth import OAuthError, receive_oauth_callback


class GmailError(RuntimeError):
    """A safe Gmail connector failure."""


class GmailApiError(GmailError):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


class GmailTokenVault(Protocol):
    def store(self, record: dict[str, Any]) -> None: ...

    def load(self) -> dict[str, Any] | None: ...


JsonTransport = Callable[[Request, int], dict[str, Any]]


class GmailConnector:
    REDIRECT_URI = "http://127.0.0.1:8766/callback"
    SCOPES = (
        "https://www.googleapis.com/auth/gmail.readonly "
        "https://www.googleapis.com/auth/gmail.compose"
    )
    MAX_RESULTS = 8
    MAX_BODY_CHARS = 8_000

    def __init__(
        self,
        *,
        client_id: str | None,
        client_secret: str | None,
        token_vault: GmailTokenVault,
        transport: JsonTransport | None = None,
        browser_open=None,
        clock=time.time,
    ) -> None:
        self._client_id = (client_id or "").strip()
        self._client_secret = (client_secret or "").strip()
        self._vault = token_vault
        self._transport = transport or self._http_json
        self._browser_open = browser_open
        self._clock = clock
        self._access_token: str | None = None
        self._access_expires_at = 0.0
        self._last_search_ids: set[str] = set()

    def connect(self, _arguments: Mapping[str, object]) -> str:
        self._require_client()
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(
            hashlib.sha256(verifier.encode("ascii")).digest()
        ).rstrip(b"=").decode("ascii")
        query = urlencode({
            "client_id": self._client_id,
            "redirect_uri": self.REDIRECT_URI,
            "response_type": "code",
            "scope": self.SCOPES,
            "access_type": "offline",
            "prompt": "consent",
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        })
        try:
            result = receive_oauth_callback(
                service="Google",
                port=8766,
                authorize_url="https://accounts.google.com/o/oauth2/v2/auth?" + query,
                browser_open=self._browser_open or webbrowser.open,
                clock=self._clock,
            )
        except OAuthError as exc:
            raise GmailError(str(exc)) from exc
        if result.get("state") != state:
            raise GmailError("Google sign-in state did not match; authorization was cancelled.")
        if result.get("error"):
            raise GmailError("Google authorization was declined or failed.")
        if not result.get("code"):
            raise GmailError("Google sign-in timed out before authorization completed.")
        token = self._token_request({
            "client_id": self._client_id,
            "client_secret": self._client_secret,
            "code": result["code"],
            "code_verifier": verifier,
            "grant_type": "authorization_code",
            "redirect_uri": self.REDIRECT_URI,
        })
        refresh_token = token.get("refresh_token")
        if not isinstance(refresh_token, str) or not refresh_token:
            raise GmailError(
                "Google did not issue offline access. Reconnect and approve the requested access."
            )
        self._store_token({"refresh_token": refresh_token})
        self._set_access_token(token)
        return (
            "Gmail is connected. JARVIS can search/read messages and create drafts or send mail "
            "after your approval."
        )

    def search(self, arguments: Mapping[str, object]) -> str:
        query = self._text(arguments, "query").strip()
        if not query or len(query) > 500:
            raise ValueError("Gmail search text must contain 1 to 500 characters.")
        self._last_search_ids.clear()
        params = urlencode({"q": query, "maxResults": self.MAX_RESULTS})
        result = self._api("GET", "/users/me/messages?" + params)
        messages = result.get("messages", [])
        if not isinstance(messages, list) or not messages:
            return f"No Gmail messages matched {query!r}."
        lines: list[str] = []
        for item in messages[: self.MAX_RESULTS]:
            if not isinstance(item, dict) or not isinstance(item.get("id"), str):
                continue
            message_id = item["id"]
            self._last_search_ids.add(message_id)
            metadata = self._api(
                "GET",
                "/users/me/messages/" + message_id + "?" + urlencode({
                    "format": "metadata",
                    "metadataHeaders": ["From", "Subject", "Date"],
                }, doseq=True),
            )
            headers = self._headers(metadata.get("payload", {}).get("headers", []))
            lines.append(
                f"ID: {message_id}\nFrom: {headers.get('from', '(unknown)')}\n"
                f"Date: {headers.get('date', '(unknown)')}\n"
                f"Subject: {headers.get('subject', '(no subject)')}"
            )
        return "\n\n".join(lines) if lines else "Gmail returned no readable message results."

    def read(self, arguments: Mapping[str, object]) -> str:
        message_id = self._text(arguments, "message_id").strip()
        if message_id not in self._last_search_ids:
            raise GmailError(
                "Search Gmail first and read only a message ID from the returned results."
            )
        message = self._api("GET", f"/users/me/messages/{message_id}?format=full")
        headers = self._headers(message.get("payload", {}).get("headers", []))
        body = self._plain_text(message.get("payload", {}))
        return (
            f"From: {headers.get('from', '(unknown)')}\n"
            f"To: {headers.get('to', '(unknown)')}\n"
            f"Date: {headers.get('date', '(unknown)')}\n"
            f"Subject: {headers.get('subject', '(no subject)')}\n\n"
            f"{body[:self.MAX_BODY_CHARS]}"
        )

    def create_draft(self, arguments: Mapping[str, object]) -> str:
        raw = self._encoded_message(arguments)
        result = self._api("POST", "/users/me/drafts", body={"message": {"raw": raw}})
        draft = result.get("id")
        if not isinstance(draft, str):
            raise GmailError("Gmail did not confirm the draft was created.")
        return f"Created Gmail draft {draft}."

    def send(self, arguments: Mapping[str, object]) -> str:
        raw = self._encoded_message(arguments)
        result = self._api("POST", "/users/me/messages/send", body={"raw": raw})
        message_id = result.get("id")
        if not isinstance(message_id, str):
            raise GmailError("Gmail did not confirm the message was sent.")
        return f"Gmail confirmed sending the message (ID {message_id})."

    def _encoded_message(self, arguments: Mapping[str, object]) -> str:
        recipient = self._text(arguments, "to").strip()
        subject = self._text(arguments, "subject").strip()
        body = self._text(arguments, "body")
        if not recipient or len(recipient) > 500 or any(c in recipient for c in "\r\n"):
            raise ValueError("Enter a valid recipient address or comma-separated address list.")
        addresses = [address for _, address in getaddresses([recipient])]
        if not addresses or any(
            "@" not in address or address.startswith("@") or address.endswith("@")
            for address in addresses
        ):
            raise ValueError("Enter a valid recipient address or comma-separated address list.")
        if not subject or len(subject) > 200 or any(c in subject for c in "\r\n"):
            raise ValueError("Email subject must contain 1 to 200 characters on one line.")
        if len(body) > 20_000:
            raise ValueError("Email body cannot exceed 20,000 characters.")
        message = EmailMessage()
        message["To"] = recipient
        message["Subject"] = subject
        message.set_content(body)
        return base64.urlsafe_b64encode(message.as_bytes()).decode("ascii").rstrip("=")

    def _api(self, method: str, path: str, *, body: dict[str, Any] | None = None) -> dict[str, Any]:
        token = self._get_access_token()
        try:
            return self._api_request(method, path, token, body)
        except GmailApiError as exc:
            if exc.status != 401:
                raise
            self._access_token = None
            self._access_expires_at = 0
            return self._api_request(method, path, self._get_access_token(), body)

    def _api_request(
        self, method: str, path: str, token: str, body: dict[str, Any] | None
    ) -> dict[str, Any]:
        request = Request(
            "https://gmail.googleapis.com/gmail/v1" + path,
            data=json.dumps(body).encode("utf-8") if body is not None else None,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            method=method,
        )
        return self._transport(request, 20)

    def _get_access_token(self) -> str:
        if self._access_token and self._clock() < self._access_expires_at:
            return self._access_token
        try:
            saved = self._vault.load()
        except OAuthError as exc:
            raise GmailError(str(exc)) from exc
        refresh_token = saved.get("refresh_token") if saved else None
        if not isinstance(refresh_token, str) or not refresh_token:
            raise GmailError("Gmail is not connected. Ask JARVIS to connect Gmail first.")
        token = self._token_request({
            "client_id": self._client_id,
            "client_secret": self._client_secret,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        })
        updated_refresh = token.get("refresh_token")
        if isinstance(updated_refresh, str) and updated_refresh:
            self._store_token({"refresh_token": updated_refresh})
        self._set_access_token(token)
        if not self._access_token:
            raise GmailError("Google token refresh failed. Reconnect Gmail.")
        return self._access_token

    def _set_access_token(self, token: Mapping[str, Any]) -> None:
        value = token.get("access_token")
        if not isinstance(value, str) or not value:
            raise GmailError("Google did not return an access token.")
        self._access_token = value
        self._access_expires_at = self._clock() + int(token.get("expires_in", 3600)) - 60

    def _store_token(self, record: dict[str, Any]) -> None:
        try:
            self._vault.store(record)
        except OAuthError as exc:
            raise GmailError(str(exc)) from exc

    def _token_request(self, values: dict[str, str]) -> dict[str, Any]:
        request = Request(
            "https://oauth2.googleapis.com/token",
            data=urlencode(values).encode("ascii"),
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        return self._transport(request, 20)

    def _require_client(self) -> None:
        if not self._client_id or not self._client_secret:
            raise GmailError(
                "Set GMAIL_CLIENT_ID and GMAIL_CLIENT_SECRET in .env from a Google OAuth "
                "desktop app. "
                f"Enable the Gmail API and add {self.REDIRECT_URI} as an authorized redirect URI."
            )

    @staticmethod
    def _text(arguments: Mapping[str, object], name: str) -> str:
        value = arguments.get(name)
        if not isinstance(value, str):
            raise TypeError(f"Gmail argument {name!r} must be text.")
        return value

    @staticmethod
    def _headers(values: object) -> dict[str, str]:
        if not isinstance(values, list):
            return {}
        return {
            str(item.get("name", "")).casefold(): str(item.get("value", ""))
            for item in values if isinstance(item, dict)
        }

    @classmethod
    def _plain_text(cls, part: object) -> str:
        if not isinstance(part, dict):
            return ""
        mime_type = part.get("mimeType")
        data = part.get("body", {}).get("data") if isinstance(part.get("body"), dict) else None
        if mime_type == "text/plain" and isinstance(data, str):
            try:
                return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode(
                    "utf-8", errors="replace"
                )
            except (ValueError, UnicodeEncodeError):
                return ""
        children = part.get("parts", [])
        if isinstance(children, list):
            for child in children:
                text = cls._plain_text(child)
                if text:
                    return text
        return ""

    @staticmethod
    def _http_json(request: Request, timeout: int) -> dict[str, Any]:
        try:
            with urlopen(request, timeout=timeout) as response:
                payload = response.read()
        except HTTPError as exc:
            try:
                error = json.loads(exc.read().decode("utf-8"))
                message = str(error.get("error", {}).get("message", ""))
            except (ValueError, AttributeError, UnicodeDecodeError):
                message = ""
            raise GmailApiError(
                exc.code, f"Gmail returned HTTP {exc.code}. {message}".strip()
            ) from exc
        except URLError as exc:
            raise GmailError(
                "JARVIS could not reach Google. Check your internet connection."
            ) from exc
        try:
            result = json.loads(payload.decode("utf-8")) if payload else {}
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise GmailError("Google returned an unreadable response.") from exc
        if not isinstance(result, dict):
            raise GmailError("Google returned an unexpected response format.")
        return result
