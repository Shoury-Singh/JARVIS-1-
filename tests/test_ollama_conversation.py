"""Ollama stays local and routes model tools back through the application."""

import json
from io import BytesIO
from urllib.error import HTTPError
from urllib.request import Request
import unittest

from core.conversation import ConversationError
from core.ollama_conversation import OllamaConversation
from security.permissions import RiskLevel
from tools.registry import Tool, ToolRegistry
from voice.language import ConversationLanguage


class OllamaConversationTests(unittest.TestCase):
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

    @staticmethod
    def _reply(message: dict[str, object]) -> bytes:
        return json.dumps({"message": message}).encode("utf-8")

    def test_local_chat_uses_loopback_and_keeps_hindi_reply(self) -> None:
        requests: list[Request] = []

        def requester(request: Request, _timeout: int) -> bytes:
            requests.append(request)
            return self._reply({"role": "assistant", "content": "नमस्ते!"})

        conversation = OllamaConversation(self.registry, requester=requester)
        answer = conversation.respond(
            "नमस्ते",
            language=ConversationLanguage.HINDI,
            execute_tool=lambda _name, _args: self.fail("No tool should run."),
        )
        self.assertEqual(answer, "नमस्ते!")
        self.assertEqual(requests[0].full_url, "http://127.0.0.1:11434/api/chat")
        payload = json.loads(requests[0].data)
        self.assertFalse(payload["stream"])
        self.assertEqual(payload["options"]["num_ctx"], 8192)
        self.assertIn("Hindi", payload["messages"][0]["content"])

    def test_local_tool_call_routes_to_registered_application_executor(self) -> None:
        requests: list[Request] = []

        def requester(request: Request, _timeout: int) -> bytes:
            requests.append(request)
            if len(requests) == 1:
                return self._reply(
                    {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "function": {
                                    "name": "read_note",
                                    "arguments": {"path": "notes.txt"},
                                }
                            }
                        ],
                    }
                )
            return self._reply({"role": "assistant", "content": "I found the note."})

        conversation = OllamaConversation(self.registry, requester=requester)
        executed: list[tuple[str, dict[str, object]]] = []
        answer = conversation.respond(
            "Read my note",
            language=ConversationLanguage.ENGLISH,
            execute_tool=lambda name, args: executed.append((name, dict(args))) or "note contents",
        )
        self.assertEqual(answer, "I found the note.")
        self.assertEqual(executed, [("read_note", {"path": "notes.txt"})])
        second_payload = json.loads(requests[1].data)
        self.assertEqual(second_payload["messages"][-1]["content"], "note contents")

    def test_attached_context_is_sent_for_one_turn_but_not_kept_in_history(self) -> None:
        requests: list[Request] = []

        def requester(request: Request, _timeout: int) -> bytes:
            requests.append(request)
            return self._reply({"role": "assistant", "content": "The answer is 42."})

        conversation = OllamaConversation(self.registry, requester=requester)
        conversation.respond(
            "Summarize this",
            language=ConversationLanguage.ENGLISH,
            execute_tool=lambda _name, _args: "",
            context="A private report says 42.",
        )
        conversation.respond(
            "What did I ask earlier?",
            language=ConversationLanguage.ENGLISH,
            execute_tool=lambda _name, _args: "",
        )

        first_messages = json.loads(requests[0].data)["messages"]
        second_messages = json.loads(requests[1].data)["messages"]
        self.assertIn("A private report says 42.", first_messages[-1]["content"])
        self.assertNotIn("A private report says 42.", json.dumps(second_messages))

    def test_refuses_non_loopback_ollama_hosts(self) -> None:
        with self.assertRaises(ConversationError):
            OllamaConversation(self.registry, base_url="http://example.com:11434")

    def test_model_health_reports_when_model_is_missing(self) -> None:
        conversation = OllamaConversation(
            self.registry,
            requester=lambda _request, _timeout: b'{"models":[]}',
        )
        ready, message = conversation.check_available()
        self.assertFalse(ready)
        self.assertIn("ollama pull qwen3.5:2b", message)

    def test_server_rejection_detail_is_reported_to_the_user(self) -> None:
        def requester(_request: Request, _timeout: int) -> bytes:
            raise HTTPError(
                "http://127.0.0.1:11434/api/chat",
                400,
                "Bad Request",
                {},
                BytesIO(b'{"error":"context length exceeded"}'),
            )

        conversation = OllamaConversation(self.registry, requester=requester)
        with self.assertRaisesRegex(ConversationError, "context length exceeded"):
            conversation.respond(
                "hello",
                language=ConversationLanguage.ENGLISH,
                execute_tool=lambda _name, _args: "unused",
            )


if __name__ == "__main__":
    unittest.main()
