"""Provider adapters preserve the registered-tool permission boundary."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from core.anthropic_conversation import AnthropicConversation
from core.conversation import ConversationError
from core.hybrid_conversation import HybridConversation
from core.openai_compatible_conversation import OpenAICompatibleConversation
from core.provider_factory import create_conversation
from security.permissions import RiskLevel
from tools.registry import Tool, ToolRegistry
from voice.language import ConversationLanguage


class FakeChatCompletions:
    def __init__(self, responses: list[object]) -> None:
        self.responses = responses
        self.requests: list[dict[str, object]] = []

    def create(self, **request: object) -> object:
        self.requests.append(request)
        return self.responses.pop(0)


class FakeAnthropicMessages:
    def __init__(self, responses: list[object]) -> None:
        self.responses = responses
        self.requests: list[dict[str, object]] = []

    def create(self, **request: object) -> object:
        self.requests.append(request)
        return self.responses.pop(0)


class ModelProviderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.registry = ToolRegistry()
        self.registry.register(
            Tool(
                name="read_note",
                description="Read a note.",
                risk_level=RiskLevel.OBSERVE,
                run=lambda _arguments: "note",
                allowed_arguments=frozenset({"path"}),
                argument_types={"path": str},
            )
        )
        self.registry.register(
            Tool(
                name="write_note",
                description="Write a note.",
                risk_level=RiskLevel.CONTROLLED,
                run=lambda _arguments: "saved",
                allowed_arguments=frozenset({"path"}),
                argument_types={"path": str},
            )
        )

    @staticmethod
    def _chat_response(content: str = "", tool_calls: list[object] | None = None) -> object:
        message = SimpleNamespace(content=content, tool_calls=tool_calls or [])
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])

    @staticmethod
    def _chat_call(name: str, arguments: str, call_id: str) -> object:
        function = SimpleNamespace(name=name, arguments=arguments)
        return SimpleNamespace(id=call_id, function=function)

    def test_openai_compatible_provider_routes_only_registered_tools(self) -> None:
        client = SimpleNamespace(
            chat=SimpleNamespace(
                completions=FakeChatCompletions(
                    [
                        self._chat_response(
                            tool_calls=[
                                self._chat_call("read_note", '{"path":"notes.txt"}', "call-1")
                            ]
                        ),
                        self._chat_response("I found the note."),
                    ]
                )
            )
        )
        conversation = OpenAICompatibleConversation(
            self.registry,
            provider_name="Gemini",
            model="test-model",
            base_url="https://example.test/v1/",
            api_key="test-key",
            api_key_name="TEST_KEY",
            client=client,
        )
        executed: list[tuple[str, dict[str, object]]] = []

        answer = conversation.respond(
            "Read my note",
            language=ConversationLanguage.ENGLISH,
            context="Attachment contents",
            execute_tool=lambda name, arguments: (
                executed.append((name, dict(arguments))) or "note contents"
            ),
        )

        self.assertEqual(answer, "I found the note.")
        self.assertEqual(executed, [("read_note", {"path": "notes.txt"})])
        first_request = client.chat.completions.requests[0]
        self.assertEqual(first_request["tools"][0]["function"]["name"], "read_note")
        self.assertTrue(
            any(
                item.get("role") == "user" and "Attachment contents" in item.get("content", "")
                for item in first_request["messages"]
            )
        )
        self.assertEqual(
            client.chat.completions.requests[1]["messages"][-1],
            {"role": "tool", "tool_call_id": "call-1", "content": "note contents"},
        )

    def test_compatible_provider_stops_after_one_controlled_action(self) -> None:
        client = SimpleNamespace(
            chat=SimpleNamespace(
                completions=FakeChatCompletions(
                    [
                        self._chat_response(
                            tool_calls=[
                                self._chat_call("write_note", '{"path":"one.txt"}', "call-1"),
                                self._chat_call("write_note", '{"path":"two.txt"}', "call-2"),
                            ]
                        )
                    ]
                )
            )
        )
        conversation = OpenAICompatibleConversation(
            self.registry,
            provider_name="llama.cpp",
            model="local-model",
            base_url="http://127.0.0.1:8080/v1",
            api_key=None,
            api_key_name="",
            local=True,
            client=client,
        )
        executed: list[str] = []

        conversation.respond(
            "Write two notes",
            language=ConversationLanguage.ENGLISH,
            execute_tool=lambda name, arguments: executed.append(arguments["path"]) or "saved",
        )

        self.assertEqual(executed, ["one.txt"])

    def test_local_compatible_provider_rejects_remote_endpoint(self) -> None:
        with self.assertRaisesRegex(ConversationError, "loopback"):
            OpenAICompatibleConversation(
                self.registry,
                provider_name="llama.cpp",
                model="local-model",
                base_url="http://example.com:8080/v1",
                api_key=None,
                api_key_name="",
                local=True,
                client=object(),
            )

    def test_anthropic_native_api_routes_registered_tool_results(self) -> None:
        class FakeToolUse:
            type = "tool_use"
            id = "toolu-1"
            name = "read_note"
            input = {"path": "notes.txt"}

            def model_dump(self, *, mode: str, exclude_none: bool) -> dict[str, object]:
                return {
                    "type": self.type,
                    "id": self.id,
                    "name": self.name,
                    "input": self.input,
                }

        client = SimpleNamespace(
            messages=FakeAnthropicMessages(
                [
                    SimpleNamespace(content=[FakeToolUse()]),
                    SimpleNamespace(
                        content=[SimpleNamespace(type="text", text="I found the note.")]
                    ),
                ]
            )
        )
        conversation = AnthropicConversation(self.registry, client=client)
        executed: list[tuple[str, dict[str, object]]] = []

        answer = conversation.respond(
            "Read my note",
            language=ConversationLanguage.ENGLISH,
            context="Attachment contents",
            execute_tool=lambda name, arguments: (
                executed.append((name, dict(arguments))) or "note contents"
            ),
        )

        self.assertEqual(answer, "I found the note.")
        self.assertEqual(executed, [("read_note", {"path": "notes.txt"})])
        self.assertEqual(client.messages.requests[0]["tools"][0]["name"], "read_note")
        self.assertIn("Attachment contents", client.messages.requests[0]["messages"][0]["content"])
        self.assertEqual(
            client.messages.requests[1]["messages"][-1]["content"][0]["tool_use_id"],
            "toolu-1",
        )

    def test_anthropic_stops_after_one_controlled_action(self) -> None:
        def make_tool_use(index: int) -> SimpleNamespace:
            return SimpleNamespace(
                type="tool_use",
                id=f"toolu-{index}",
                name="write_note",
                input={"path": f"{index}.txt"},
                model_dump=lambda **_kwargs: {
                    "type": "tool_use",
                    "id": f"toolu-{index}",
                    "name": "write_note",
                    "input": {"path": f"{index}.txt"},
                },
            )

        blocks = [make_tool_use(index) for index in (1, 2)]
        client = SimpleNamespace(
            messages=FakeAnthropicMessages([SimpleNamespace(content=blocks)])
        )
        conversation = AnthropicConversation(self.registry, client=client)
        executed: list[str] = []

        conversation.respond(
            "Write two notes",
            language=ConversationLanguage.ENGLISH,
            execute_tool=lambda _name, arguments: executed.append(arguments["path"]) or "saved",
        )

        self.assertEqual(executed, ["1.txt"])

    def test_anthropic_image_analysis_uses_no_tools(self) -> None:
        client = SimpleNamespace(
            messages=FakeAnthropicMessages(
                [
                    SimpleNamespace(
                        content=[SimpleNamespace(type="text", text="A settings window.")]
                    )
                ]
            )
        )
        conversation = AnthropicConversation(self.registry, client=client)

        answer = conversation.respond_with_image(
            "What is shown?",
            b"jpeg bytes",
            ConversationLanguage.ENGLISH,
        )

        request = client.messages.requests[0]
        self.assertEqual(answer, "A settings window.")
        self.assertNotIn("tools", request)
        image_source = request["messages"][0]["content"][0]["source"]
        self.assertEqual(image_source["type"], "base64")
        self.assertEqual(image_source["media_type"], "image/jpeg")

    def test_gemini_image_analysis_disables_tools(self) -> None:
        client = SimpleNamespace(
            chat=SimpleNamespace(
                completions=FakeChatCompletions(
                    [self._chat_response("A settings window.")]
                )
            )
        )
        conversation = OpenAICompatibleConversation(
            self.registry,
            provider_name="Gemini",
            model="test-model",
            base_url="https://example.test/v1",
            api_key="test-key",
            api_key_name="TEST_KEY",
            client=client,
        )

        answer = conversation.respond_with_image(
            "What is shown?",
            b"jpeg bytes",
            ConversationLanguage.ENGLISH,
        )

        request = client.chat.completions.requests[0]
        self.assertEqual(answer, "A settings window.")
        self.assertEqual(request["tools"], [])
        self.assertEqual(request["tool_choice"], "none")
        self.assertIn("data:image/jpeg;base64,", request["messages"][1]["content"][1]["image_url"]["url"])

    def test_provider_factory_reports_missing_credentials_and_unknown_backend(self) -> None:
        with patch.dict("os.environ", {"GEMINI_API_KEY": ""}, clear=True):
            conversation, status = create_conversation(self.registry, backend="gemini")
            self.assertIsNone(conversation)
            self.assertIn("GEMINI_API_KEY", status)

        conversation, status = create_conversation(self.registry, backend="unsupported")
        self.assertIsNone(conversation)
        self.assertIn("llamacpp", status)

    def test_provider_factory_builds_each_configured_backend(self) -> None:
        environment = {
            "OPENAI_API_KEY": "openai-test",
            "ANTHROPIC_API_KEY": "anthropic-test",
            "GEMINI_API_KEY": "gemini-test",
            "JARVIS_LLAMACPP_URL": "http://127.0.0.1:8080/v1",
        }
        created = object()
        with (
            patch.dict("os.environ", environment, clear=True),
            patch("core.provider_factory.OpenAIConversation", return_value=created),
            patch("core.provider_factory.AnthropicConversation", return_value=created),
            patch("core.provider_factory.OpenAICompatibleConversation", return_value=created),
        ):
            for backend, expected_status in (
                ("openai", "OpenAI"),
                ("anthropic", "Anthropic"),
                ("gemini", "Google Gemini"),
                ("llamacpp", "llama.cpp"),
            ):
                with self.subTest(backend=backend):
                    conversation, status = create_conversation(
                        self.registry,
                        backend=backend,
                    )
                    self.assertIs(conversation, created)
                    self.assertIn(expected_status, status)

    def test_hybrid_factory_keeps_local_backend_when_cloud_is_configured(self) -> None:
        local = SimpleNamespace(check_available=lambda: (False, "Ollama is offline."))
        cloud = object()
        connectivity = SimpleNamespace(online=None, start=lambda: None, stop=lambda: None)
        with (
            patch.dict(
                "os.environ",
                {"JARVIS_CLOUD_BACKEND": "openai", "OPENAI_API_KEY": "test-key"},
                clear=True,
            ),
            patch("core.provider_factory.OllamaConversation", return_value=local),
            patch("core.provider_factory.OpenAIConversation", return_value=cloud),
            patch("core.provider_factory.ConnectivityMonitor", return_value=connectivity),
        ):
            conversation, status = create_conversation(self.registry, backend="hybrid")

        self.assertIsInstance(conversation, HybridConversation)
        self.assertIs(conversation._local, local)
        self.assertIs(conversation._cloud, cloud)
        self.assertIn("only while online", status)
        self.assertIn("local Piper", status)

    def test_hybrid_factory_degrades_to_local_when_cloud_credentials_are_missing(self) -> None:
        local = SimpleNamespace(check_available=lambda: (True, "Ollama is ready."))
        connectivity = SimpleNamespace(online=None, start=lambda: None, stop=lambda: None)
        with (
            patch.dict("os.environ", {}, clear=True),
            patch("core.provider_factory.OllamaConversation", return_value=local),
            patch("core.provider_factory.ConnectivityMonitor", return_value=connectivity),
        ):
            conversation, status = create_conversation(self.registry, backend="hybrid")

        self.assertIsInstance(conversation, HybridConversation)
        self.assertIs(conversation._local, local)
        self.assertIsNone(conversation._cloud)
        self.assertIn("OPENAI_API_KEY", status)


if __name__ == "__main__":
    unittest.main()
