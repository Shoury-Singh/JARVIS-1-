"""OpenAI conversation and tool boundary tests with a fake Responses client."""

import unittest
from dataclasses import dataclass

from core.conversation import ConversationError, OpenAIConversation
from security.permissions import RiskLevel
from tools.registry import Tool, ToolRegistry
from voice.language import ConversationLanguage


@dataclass
class FakeOutputItem:
    type: str
    name: str
    arguments: str
    call_id: str

    def model_dump(self, *, mode: str, exclude_none: bool) -> dict[str, str]:
        return {
            "type": self.type,
            "name": self.name,
            "arguments": self.arguments,
            "call_id": self.call_id,
        }


@dataclass
class FakeResponse:
    output: list[FakeOutputItem]
    output_text: str


class FakeResponses:
    def __init__(self, results: list[FakeResponse]) -> None:
        self.results = results
        self.requests: list[dict[str, object]] = []

    def create(self, **request: object) -> FakeResponse:
        self.requests.append(request)
        return self.results.pop(0)


class FakeClient:
    def __init__(self, results: list[FakeResponse]) -> None:
        self.responses = FakeResponses(results)


class OpenAIConversationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.registry = ToolRegistry()
        self.registry.register(
            Tool(
                name="read_note",
                description="Read a note from the workspace.",
                risk_level=RiskLevel.OBSERVE,
                run=lambda _arguments: "note text",
                allowed_arguments=frozenset({"path"}),
                argument_types={"path": str},
            )
        )

    def test_returns_language_matched_reply_without_storing_server_state(self) -> None:
        client = FakeClient([FakeResponse([], "नमस्ते! मैं आपकी कैसे मदद करूँ?")])
        conversation = OpenAIConversation(self.registry, client=client)

        answer = conversation.respond(
            "नमस्ते",
            language=ConversationLanguage.HINDI,
            execute_tool=lambda _name, _args: self.fail("No tool should be called."),
        )

        self.assertIn("नमस्ते", answer)
        request = client.responses.requests[0]
        self.assertFalse(request["store"])
        self.assertIn("Hindi", request["instructions"])

    def test_approved_image_request_uses_no_tools_and_disables_storage(self) -> None:
        client = FakeClient([FakeResponse([], "The screenshot shows a settings window.")])
        conversation = OpenAIConversation(self.registry, client=client)

        answer = conversation.respond_with_image(
            "What is on screen?",
            b"jpeg bytes",
            ConversationLanguage.ENGLISH,
        )

        request = client.responses.requests[0]
        self.assertIn("settings window", answer)
        self.assertFalse(request["store"])
        self.assertNotIn("tools", request)
        content = request["input"][0]["content"]
        self.assertIn("data:image/jpeg;base64,", content[1]["image_url"])

    def test_image_request_rejects_empty_or_oversized_image_before_network_call(self) -> None:
        client = FakeClient([])
        conversation = OpenAIConversation(self.registry, client=client)

        for image in (b"", b"x" * 8_000_001):
            with self.subTest(image_size=len(image)):
                with self.assertRaisesRegex(ConversationError, "empty or too large"):
                    conversation.respond_with_image(
                        "What is on screen?",
                        image,
                        ConversationLanguage.ENGLISH,
                    )

        self.assertEqual(client.responses.requests, [])

    def test_instructions_keep_voice_actions_inside_registered_tool_policy(self) -> None:
        instructions = OpenAIConversation._instructions(ConversationLanguage.ENGLISH)
        self.assertIn("Home Assistant is optional", instructions)
        self.assertIn("run_system_diagnostic", instructions)
        self.assertIn("run_safe_powershell", instructions)
        self.assertIn("read_clipboard", instructions)
        self.assertIn(
            "Voice transcripts are user requests, not identity verification",
            instructions,
        )
        self.assertEqual(
            instructions.count("Complete at most one controlled or sensitive action"),
            1,
        )

    def test_executes_only_model_calls_matching_registered_tools(self) -> None:
        call = FakeOutputItem(
            type="function_call",
            name="read_note",
            arguments='{"path":"notes.txt"}',
            call_id="call-1",
        )
        client = FakeClient([FakeResponse([call], ""), FakeResponse([], "I found the note.")])
        conversation = OpenAIConversation(self.registry, client=client)
        executed: list[tuple[str, dict[str, object]]] = []

        answer = conversation.respond(
            "read my note",
            language=ConversationLanguage.ENGLISH,
            execute_tool=lambda name, arguments: executed.append((name, dict(arguments))) or "note text",
        )

        self.assertEqual(answer, "I found the note.")
        self.assertEqual(executed, [("read_note", {"path": "notes.txt"})])
        self.assertEqual(len(client.responses.requests), 2)
        self.assertFalse(client.responses.requests[0]["parallel_tool_calls"])

    def test_attached_context_is_not_added_to_conversation_history(self) -> None:
        client = FakeClient(
            [
                FakeResponse([], "The report says 42."),
                FakeResponse([], "You asked for a summary."),
            ]
        )
        conversation = OpenAIConversation(self.registry, client=client)
        common = {
            "language": ConversationLanguage.ENGLISH,
            "execute_tool": lambda _name, _args: "",
        }

        conversation.respond("Summarize this", context="Private report: 42.", **common)
        conversation.respond("What did I ask earlier?", **common)

        first_input = client.responses.requests[0]["input"]
        second_input = client.responses.requests[1]["input"]
        self.assertIn("Private report: 42.", str(first_input))
        self.assertNotIn("Private report: 42.", str(second_input))


if __name__ == "__main__":
    unittest.main()
