"""Local/cloud routing and offline fallback tests."""

import unittest

from core.connectivity import ConnectivityMonitor
from core.conversation import ConversationError
from core.hybrid_conversation import HybridConversation, TaskRoute, TaskRouter
from security.permissions import RiskLevel
from tools.registry import Tool, ToolRegistry
from voice.language import ConversationLanguage


class FakeConnectivity:
    def __init__(self, online: bool | None) -> None:
        self.online = online
        self.check_count = 0

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass

    def check_now(self) -> bool:
        self.check_count += 1
        self.online = True
        return True


class FakeBackend:
    def __init__(
        self,
        response: str = "answer",
        *,
        error: ConversationError | None = None,
        image_response: str = "image answer",
        image_error: ConversationError | None = None,
    ) -> None:
        self.response = response
        self.error = error
        self.image_response = image_response
        self.image_error = image_error
        self.requests: list[tuple[str, str | None]] = []
        self.image_requests: list[tuple[str, bytes]] = []
        self.tool_result: str | None = None

    def respond(
        self,
        message: str,
        *,
        language: ConversationLanguage,
        execute_tool,
        context: str | None = None,
    ) -> str:
        self.requests.append((message, context))
        if self.error is not None:
            raise self.error
        if self.tool_result is not None:
            self.tool_result = execute_tool("delete_file", {"path": "important.txt"})
        return self.response

    def respond_with_image(
        self,
        prompt: str,
        image: bytes,
        language: ConversationLanguage,
    ) -> str:
        self.image_requests.append((prompt, image))
        if self.image_error is not None:
            raise self.image_error
        return self.image_response


class HybridConversationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.local = FakeBackend("local answer", image_response="local image answer")
        self.cloud = FakeBackend("cloud answer")
        self.connectivity = FakeConnectivity(True)
        self.cloud_registry = ToolRegistry()
        self.cloud_registry.register(
            Tool(
                name="search_web",
                description="Search the public web.",
                risk_level=RiskLevel.OBSERVE,
                run=lambda _arguments: "results",
            )
        )
        self.conversation = HybridConversation(
            local=self.local,
            cloud=self.cloud,
            connectivity=self.connectivity,
            cloud_registry=self.cloud_registry,
            cloud_name="OpenAI",
        )

    def test_private_tasks_stay_local_and_explicit_research_uses_cloud(self) -> None:
        self.assertEqual(self.conversation.respond(
            "Summarize my Gmail inbox",
            language=ConversationLanguage.ENGLISH,
            execute_tool=lambda _name, _arguments: "inbox",
        ), "local answer")
        self.assertEqual(self.conversation.respond(
            "Search the web for current Python release notes",
            language=ConversationLanguage.ENGLISH,
            execute_tool=lambda _name, _arguments: "results",
        ), "cloud answer")
        self.assertEqual(len(self.local.requests), 1)
        self.assertEqual(len(self.cloud.requests), 1)

    def test_private_rule_has_priority_over_cloud_keywords(self) -> None:
        router = TaskRouter()
        self.assertEqual(
            router.route("Search my personal files for Python code"),
            TaskRoute.LOCAL,
        )
        self.assertEqual(
            router.route("Research the latest Python release online"),
            TaskRoute.CLOUD,
        )

    def test_offline_requests_stay_local(self) -> None:
        self.connectivity.online = False
        answer = self.conversation.respond(
            "Debug this Python code",
            language=ConversationLanguage.ENGLISH,
            execute_tool=lambda _name, _arguments: "not run",
        )
        self.assertEqual(answer, "local answer")
        self.assertEqual(self.cloud.requests, [])

    def test_cloud_failure_refreshes_status_then_falls_back_to_local(self) -> None:
        self.cloud.error = ConversationError("cloud unavailable")
        answer = self.conversation.respond(
            "Debug this Python code",
            language=ConversationLanguage.ENGLISH,
            execute_tool=lambda _name, _arguments: "not run",
        )
        self.assertEqual(answer, "local answer")
        self.assertEqual(self.connectivity.check_count, 1)

    def test_cloud_tools_are_restricted_to_registered_allowlist(self) -> None:
        self.cloud.tool_result = "requested"
        self.conversation.respond(
            "Search the web for Python news",
            language=ConversationLanguage.ENGLISH,
            execute_tool=lambda _name, _arguments: self.fail(
                "A prohibited cloud tool must not reach the brain executor."
            ),
        )
        self.assertIn("may use only public web search", self.cloud.tool_result)

    def test_approved_image_uses_cloud_online_and_local_while_offline(self) -> None:
        self.assertEqual(
            self.conversation.respond_with_image(
                "Explain this screen",
                b"jpeg",
                ConversationLanguage.ENGLISH,
            ),
            "image answer",
        )
        self.assertEqual(len(self.cloud.image_requests), 1)
        self.connectivity.online = False
        self.assertEqual(
            self.conversation.respond_with_image(
                "Explain this screen",
                b"jpeg",
                ConversationLanguage.ENGLISH,
            ),
            "local image answer",
        )
        self.assertEqual(len(self.local.image_requests), 1)
        self.assertIn("local Ollama right now", self.conversation.image_destination())

    def test_cloud_image_failure_refreshes_status_then_uses_local_vision(self) -> None:
        self.cloud.image_error = ConversationError("cloud vision unavailable")

        answer = self.conversation.respond_with_image(
            "Explain this screen",
            b"jpeg",
            ConversationLanguage.ENGLISH,
        )

        self.assertEqual(answer, "local image answer")
        self.assertEqual(self.connectivity.check_count, 1)
        self.assertEqual(len(self.local.image_requests), 1)


class ConnectivityMonitorTests(unittest.TestCase):
    def test_check_now_updates_state_and_handles_network_errors(self) -> None:
        monitor = ConnectivityMonitor(probe=lambda: True)
        self.assertTrue(monitor.check_now())
        self.assertIs(monitor.online, True)

        def disconnected() -> bool:
            raise OSError("offline")

        monitor._probe = disconnected
        self.assertFalse(monitor.check_now())
        self.assertIs(monitor.online, False)

    def test_rejects_probe_timeout_longer_than_poll_interval(self) -> None:
        with self.assertRaises(ValueError):
            ConnectivityMonitor(interval_seconds=3, timeout_seconds=3)


if __name__ == "__main__":
    unittest.main()
