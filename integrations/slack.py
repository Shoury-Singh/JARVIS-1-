"""Read-only Slack message search using a user-authorized OAuth token."""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
import webbrowser
from collections.abc import Callable, Mapping
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from integrations.oauth import OAuthError, receive_oauth_callback


class SlackError(RuntimeError):
    """A safe Slack connector failure."""


class SlackTokenVault(Protocol):
    def store(self, record: dict[str, Any]) -> None: ...

    def load(self) -> dict[str, Any] | None: ...


JsonTransport = Callable[[Request, int], dict[str, Any]]


class SlackConnector:
    REDIRECT_URI = "http://127.0.0.1:8767/callback"
    SCOPES = "search:read"
    MAX_RESULTS = 8

    def __init__(
        self,
        *,
        client_id: str | None,
        client_secret: str | None,
        token_vault: SlackTokenVault,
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
        self._refresh_token: str | None = None

    def connect(self, _arguments: Mapping[str, object]) -> str:
        self._require_client()
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(
            hashlib.sha256(verifier.encode("ascii")).digest()
        ).rstrip(b"=").decode("ascii")
        query = urlencode({
            "client_id": self._client_id,
            "user_scope": self.SCOPES,
            "redirect_uri": self.REDIRECT_URI,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        })
        try:
            result = receive_oauth_callback(
                service="Slack",
                port=8767,
                authorize_url="https://slack.com/oauth/v2/authorize?" + query,
                browser_open=self._browser_open or webbrowser.open,
                clock=self._clock,
            )
        except OAuthError as exc:
            raise SlackError(str(exc)) from exc
        if result.get("state") != state:
            raise SlackError("Slack sign-in state did not match; authorization was cancelled.")
        if result.get("error"):
            raise SlackError("Slack authorization was declined or failed.")
        if not result.get("code"):
            raise SlackError("Slack sign-in timed out before authorization completed.")
        response = self._token_request({
            "client_id": self._client_id,
            "client_secret": self._client_secret,
            "code": result["code"],
            "code_verifier": verifier,
            "redirect_uri": self.REDIRECT_URI,
            "grant_type": "authorization_code",
        })
        user = response.get("authed_user", {})
        token = user.get("access_token") if isinstance(user, dict) else None
        token = token or response.get("access_token")
        if response.get("ok") is not True or not isinstance(token, str):
            raise SlackError(
                f"Slack authorization failed: {response.get('error', 'no user access token')}"
            )
        self._access_token = token
        refresh = user.get("refresh_token") if isinstance(user, dict) else None
        refresh = refresh or response.get("refresh_token")
        self._refresh_token = refresh if isinstance(refresh, str) else None
        expires_in = user.get("expires_in") if isinstance(user, dict) else None
        expires_in = expires_in or response.get("expires_in")
        self._access_expires_at = (
            self._clock() + int(expires_in) - 60 if isinstance(expires_in, int) else 0
        )
        self._store_token({
            "access_token": self._access_token,
            "refresh_token": self._refresh_token,
            "expires_at": self._access_expires_at,
        })
        return "Slack is connected with read-only message-search access."

    def search(self, arguments: Mapping[str, object]) -> str:
        query = arguments.get("query")
        if not isinstance(query, str) or not query.strip() or len(query) > 500:
            raise ValueError("Slack search text must contain 1 to 500 characters.")
        result = self._api(
            "https://slack.com/api/search.messages?"
            + urlencode({"query": query.strip(), "count": self.MAX_RESULTS, "sort": "timestamp"})
        )
        messages = result.get("messages", {})
        matches = messages.get("matches", []) if isinstance(messages, dict) else []
        if not isinstance(matches, list) or not matches:
            return f"No Slack messages matched {query!r}."
        lines: list[str] = []
        for item in matches[: self.MAX_RESULTS]:
            if not isinstance(item, dict):
                continue
            channel = item.get("channel", {})
            channel_name = (
                channel.get("name", "unknown") if isinstance(channel, dict) else "unknown"
            )
            permalink = item.get("permalink", "")
            text = str(item.get("text", "")).replace("\r", " ").replace("\n", " ")
            lines.append(
                f"#{channel_name} — {item.get('username', 'unknown')}: "
                f"{text[:700]}\n{permalink}"
            )
        return "\n\n".join(lines) if lines else "Slack returned no readable search results."

    def _api(self, url: str) -> dict[str, Any]:
        token = self._get_access_token()
        request = Request(
            url,
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
        )
        result = self._transport(request, 20)
        if result.get("ok") is not True:
            error = str(result.get("error", "unknown_error"))
            if error in {"invalid_auth", "token_expired"} and self._refresh_token:
                self._refresh_access_token()
                request = Request(
                    url,
                    headers={
                        "Authorization": f"Bearer {self._access_token}",
                        "Accept": "application/json",
                    },
                )
                result = self._transport(request, 20)
                if result.get("ok") is True:
                    return result
                error = str(result.get("error", "unknown_error"))
            raise SlackError(f"Slack message search failed: {error}.")
        return result

    def _get_access_token(self) -> str:
        if self._access_token and (
            not self._access_expires_at or self._clock() < self._access_expires_at
        ):
            return self._access_token
        try:
            saved = self._vault.load()
        except OAuthError as exc:
            raise SlackError(str(exc)) from exc
        if saved is None:
            raise SlackError("Slack is not connected. Ask JARVIS to connect Slack first.")
        token = saved.get("access_token")
        if not isinstance(token, str) or not token:
            raise SlackError("Saved Slack authorization is incomplete. Reconnect Slack.")
        self._access_token = token
        refresh = saved.get("refresh_token")
        self._refresh_token = refresh if isinstance(refresh, str) and refresh else None
        expires_at = saved.get("expires_at", 0)
        self._access_expires_at = float(expires_at) if isinstance(expires_at, (int, float)) else 0
        if self._access_expires_at and self._clock() >= self._access_expires_at:
            if not self._refresh_token:
                raise SlackError("Slack authorization expired. Reconnect Slack.")
            self._refresh_access_token()
        return self._access_token

    def _refresh_access_token(self) -> None:
        if not self._refresh_token:
            raise SlackError("Slack authorization expired. Reconnect Slack.")
        response = self._token_request({
            "client_id": self._client_id,
            "client_secret": self._client_secret,
            "grant_type": "refresh_token",
            "refresh_token": self._refresh_token,
        })
        user = response.get("authed_user", {})
        token = user.get("access_token") if isinstance(user, dict) else None
        token = token or response.get("access_token")
        if response.get("ok") is not True or not isinstance(token, str):
            raise SlackError("Slack token refresh failed. Reconnect Slack.")
        self._access_token = token
        refresh = user.get("refresh_token") if isinstance(user, dict) else None
        refresh = refresh or response.get("refresh_token")
        if isinstance(refresh, str):
            self._refresh_token = refresh
        expires_in = user.get("expires_in") if isinstance(user, dict) else None
        expires_in = expires_in or response.get("expires_in")
        self._access_expires_at = (
            self._clock() + int(expires_in) - 60 if isinstance(expires_in, int) else 0
        )
        self._store_token({
            "access_token": self._access_token,
            "refresh_token": self._refresh_token,
            "expires_at": self._access_expires_at,
        })

    def _store_token(self, record: dict[str, Any]) -> None:
        try:
            self._vault.store(record)
        except OAuthError as exc:
            raise SlackError(str(exc)) from exc

    def _token_request(self, values: dict[str, str]) -> dict[str, Any]:
        request = Request(
            "https://slack.com/api/oauth.v2.access",
            data=urlencode(values).encode("ascii"),
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        return self._transport(request, 20)

    def _require_client(self) -> None:
        if not self._client_id or not self._client_secret:
            raise SlackError(
                "Set SLACK_CLIENT_ID and SLACK_CLIENT_SECRET in .env from a Slack app "
                "with user scope "
                f"{self.SCOPES}. Add redirect URL {self.REDIRECT_URI}."
            )

    @staticmethod
    def _http_json(request: Request, timeout: int) -> dict[str, Any]:
        try:
            with urlopen(request, timeout=timeout) as response:
                payload = response.read()
        except HTTPError as exc:
            raise SlackError(f"Slack returned HTTP {exc.code}.") from exc
        except URLError as exc:
            raise SlackError(
                "JARVIS could not reach Slack. Check your internet connection."
            ) from exc
        try:
            result = json.loads(payload.decode("utf-8")) if payload else {}
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise SlackError("Slack returned an unreadable response.") from exc
        if not isinstance(result, dict):
            raise SlackError("Slack returned an unexpected response format.")
        return result
