"""Tests for Gmail, Slack, and allowlisted Windows settings integrations."""

import base64
import json
import unittest
from email import message_from_bytes
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from integrations.gmail import GmailConnector, GmailError
from integrations.slack import SlackConnector
from security.permissions import RiskLevel
from tools.filesystem import WorkspaceFileTools
from tools.registry import build_default_registry
from tools.system_settings import SystemSettings


class MemoryVault:
    def __init__(self, value=None):
        self.value = value

    def store(self, record):
        self.value = dict(record)

    def load(self):
        return dict(self.value) if self.value is not None else None


class GmailConnectorTests(unittest.TestCase):
    def test_oauth_uses_state_pkce_and_only_requested_scopes(self) -> None:
        vault = MemoryVault()
        token_requests = []

        def callback(**kwargs):
            params = parse_qs(urlsplit(kwargs["authorize_url"]).query)
            self.assertEqual(params["code_challenge_method"], ["S256"])
            self.assertEqual(
                set(params["scope"][0].split()),
                set(GmailConnector.SCOPES.split()),
            )
            return {"state": params["state"][0], "code": "authorization-code"}

        def transport(request, _timeout):
            token_requests.append(parse_qs(request.data.decode("ascii")))
            return {
                "access_token": "access",
                "refresh_token": "refresh",
                "expires_in": 3600,
            }

        gmail = GmailConnector(
            client_id="client",
            client_secret="desktop-secret",
            token_vault=vault,
            transport=transport,
        )
        with patch("integrations.gmail.receive_oauth_callback", side_effect=callback):
            result = gmail.connect({})
        self.assertIn("Gmail is connected", result)
        self.assertEqual(vault.value, {"refresh_token": "refresh"})
        self.assertEqual(token_requests[0]["code"], ["authorization-code"])
        self.assertTrue(token_requests[0]["code_verifier"][0])

    def test_search_read_and_send_use_scoped_requests(self) -> None:
        vault = MemoryVault({"refresh_token": "refresh"})
        requests = []

        def transport(request, _timeout):
            requests.append(request)
            url = request.full_url
            if url.endswith("/token"):
                return {"access_token": "access", "expires_in": 3600}
            if url.startswith("https://gmail.googleapis.com/") and request.method == "GET":
                if "format=metadata" in url:
                    return {"payload": {"headers": [
                        {"name": "From", "value": "sender@example.com"},
                        {"name": "Subject", "value": "Project update"},
                    ]}}
                if "format=full" in url:
                    data = base64.urlsafe_b64encode(b"Meeting at 3.").decode().rstrip("=")
                    return {"payload": {
                        "mimeType": "text/plain",
                        "body": {"data": data},
                        "headers": [{"name": "Subject", "value": "Project update"}],
                    }}
                return {"messages": [{"id": "message-1"}]}
            if request.method == "POST":
                body = json.loads(request.data)
                mail = message_from_bytes(
                    base64.urlsafe_b64decode(body["raw"] + "=" * (-len(body["raw"]) % 4))
                )
                self.assertEqual(mail["To"], "owner@example.com")
                self.assertEqual(mail["Subject"], "Follow-up")
                return {"id": "sent-1"}
            self.fail(f"Unexpected Gmail request: {url}")

        gmail = GmailConnector(
            client_id="client",
            client_secret="desktop-secret",
            token_vault=vault,
            transport=transport,
        )
        found = gmail.search({"query": "from:sender@example.com"})
        self.assertIn("Project update", found)
        self.assertIn("message-1", found)
        self.assertIn("Meeting at 3.", gmail.read({"message_id": "message-1"}))
        sent = gmail.send({
            "to": "owner@example.com",
            "subject": "Follow-up",
            "body": "Thanks",
        })
        self.assertIn("Gmail confirmed sending", sent)
        self.assertTrue(all(
            request.get_header("Authorization") == "Bearer access"
            for request in requests if "gmail.googleapis.com" in request.full_url
        ))

    def test_read_requires_a_recent_search_result_and_rejects_header_injection(self) -> None:
        gmail = GmailConnector(
            client_id="client", client_secret="secret", token_vault=MemoryVault()
        )
        with self.assertRaisesRegex(GmailError, "Search Gmail first"):
            gmail.read({"message_id": "guessed-id"})
        with self.assertRaisesRegex(ValueError, "subject"):
            gmail._encoded_message({
                "to": "owner@example.com",
                "subject": "Hello\r\nBcc: other@example.com",
                "body": "text",
            })

    def test_gmail_scopes_are_limited_to_read_and_compose(self) -> None:
        self.assertEqual(
            set(GmailConnector.SCOPES.split()),
            {
                "https://www.googleapis.com/auth/gmail.readonly",
                "https://www.googleapis.com/auth/gmail.compose",
            },
        )


class SlackConnectorTests(unittest.TestCase):
    def test_oauth_requests_only_read_search_scope_with_pkce(self) -> None:
        vault = MemoryVault()
        token_requests = []

        def callback(**kwargs):
            params = parse_qs(urlsplit(kwargs["authorize_url"]).query)
            self.assertEqual(params["user_scope"], ["search:read"])
            self.assertEqual(params["code_challenge_method"], ["S256"])
            return {"state": params["state"][0], "code": "authorization-code"}

        def transport(request, _timeout):
            token_requests.append(parse_qs(request.data.decode("ascii")))
            return {
                "ok": True,
                "authed_user": {
                    "access_token": "user-access",
                    "refresh_token": "user-refresh",
                    "expires_in": 43_200,
                },
            }

        connector = SlackConnector(
            client_id="client",
            client_secret="secret",
            token_vault=vault,
            transport=transport,
        )
        with patch("integrations.slack.receive_oauth_callback", side_effect=callback):
            result = connector.connect({})
        self.assertIn("read-only", result)
        self.assertEqual(vault.value["access_token"], "user-access")
        self.assertEqual(vault.value["refresh_token"], "user-refresh")
        self.assertEqual(token_requests[0]["code"], ["authorization-code"])
        self.assertTrue(token_requests[0]["code_verifier"][0])

    def test_search_uses_authorized_user_token_and_returns_read_only_results(self) -> None:
        requests = []

        def transport(request, _timeout):
            requests.append(request)
            return {
                "ok": True,
                "messages": {"matches": [{
                    "channel": {"name": "team"},
                    "username": "alex",
                    "text": "Release notes are ready",
                    "permalink": "https://example.slack.com/archives/1",
                }]},
            }

        connector = SlackConnector(
            client_id="client",
            client_secret="secret",
            token_vault=MemoryVault({"access_token": "user-token"}),
            transport=transport,
        )
        result = connector.search({"query": "release"})
        self.assertIn("#team — alex", result)
        self.assertIn("Release notes are ready", result)
        self.assertEqual(requests[0].get_header("Authorization"), "Bearer user-token")
        self.assertEqual(parse_qs(urlsplit(requests[0].full_url).query)["query"], ["release"])

    def test_slack_requests_only_search_scope(self) -> None:
        self.assertEqual(SlackConnector.SCOPES, "search:read")


class SystemSettingsTests(unittest.TestCase):
    def test_allowlisted_setting_values_and_ranges(self) -> None:
        system = SystemSettings()
        with patch("tools.system_settings._set_volume") as set_volume:
            result = system.set({"setting": "volume", "value": "35"})
        self.assertEqual(result, "System volume set to 35%.")
        set_volume.assert_called_once_with(35)

        with self.assertRaisesRegex(ValueError, "between 0 and 100"):
            system.set({"setting": "brightness", "value": "101"})
        with self.assertRaisesRegex(ValueError, "Choose one of"):
            system.get({"setting": "shutdown"})

    def test_registered_writes_require_approval_risk(self) -> None:
        with TemporaryDirectory() as temp_dir:
            files = WorkspaceFileTools(Path(temp_dir) / "workspace")
            gmail = GmailConnector(
                client_id="client", client_secret="secret", token_vault=MemoryVault()
            )
            slack = SlackConnector(
                client_id="client", client_secret="secret", token_vault=MemoryVault()
            )
            registry = build_default_registry(files, gmail=gmail, slack=slack)
        self.assertEqual(registry.get("set_system_setting").risk_level, RiskLevel.CONTROLLED)
        self.assertEqual(registry.get("get_system_setting").risk_level, RiskLevel.OBSERVE)
        self.assertEqual(registry.get("gmail_send").risk_level, RiskLevel.CONTROLLED)
        self.assertEqual(registry.get("gmail_search").risk_level, RiskLevel.OBSERVE)
        self.assertEqual(registry.get("slack_search").risk_level, RiskLevel.OBSERVE)


if __name__ == "__main__":
    unittest.main()
