"""Request parsing and approval boundary tests."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from core.brain import JarvisBrain
from core.conversation import ConversationError
from core.intent import IntentName, IntentParser
from security.audit import AuditLogger
from security.permissions import PermissionPolicy
from tools.filesystem import WorkspaceFileTools
from tools.registry import build_default_registry
from voice.language import ConversationLanguage


class IntentParserTests(unittest.TestCase):
    def setUp(self) -> None:
        self.parser = IntentParser()

    def test_parses_file_commands_and_quoted_paths(self) -> None:
        intent = self.parser.parse('read file "class notes/week 1.txt"')
        self.assertEqual(intent.name, IntentName.READ_FILE)
        self.assertEqual(intent.arguments, {"path": "class notes/week 1.txt"})

    def test_unknown_text_is_not_a_command(self) -> None:
        intent = self.parser.parse("run format c drive")
        self.assertEqual(intent.name, IntentName.UNKNOWN)
        self.assertEqual(intent.arguments, {})

    def test_parses_spotify_and_web_launch_requests(self) -> None:
        music = self.parser.parse('play music "Lonely" on Spotify')
        self.assertEqual(music.name, IntentName.PLAY_MUSIC)
        self.assertEqual(music.arguments, {"query": "Lonely"})
        website = self.parser.parse("open website https://example.com/page")
        self.assertEqual(website.name, IntentName.OPEN_WEBSITE)

    def test_file_find_targets_personal_folders_or_explicit_computer_scan(self) -> None:
        personal = self.parser.parse('find a file named "WhatsApp Image"')
        self.assertEqual(personal.name, IntentName.SEARCH_COMPUTER_FILES)
        self.assertEqual(personal.arguments, {"query": "WhatsApp Image", "scope": "personal"})
        computer = self.parser.parse("search the whole computer for file named report")
        self.assertEqual(computer.name, IntentName.SEARCH_COMPUTER_FILES)
        self.assertEqual(computer.arguments, {"query": "report", "scope": "computer"})


class ApprovalBoundaryTests(unittest.TestCase):
    def test_create_requires_confirmation(self) -> None:
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            file_tools = WorkspaceFileTools(root / "workspace")
            brain = JarvisBrain(
                registry=build_default_registry(file_tools),
                policy=PermissionPolicy(),
                audit=AuditLogger(root / "logs" / "audit.jsonl"),
            )

            denied = brain.respond("create file draft.txt with content example")
            self.assertIn("did not run create_file", denied)
            self.assertFalse((file_tools.root / "draft.txt").exists())

            approved = brain.respond(
                "create file draft.txt with content example",
                confirm_action=lambda _tool, _arguments: True,
            )
            self.assertEqual(approved, "Created draft.txt.")
            self.assertEqual((file_tools.root / "draft.txt").read_text(encoding="utf-8"), "example")
            audit_entries = [
                json.loads(line)
                for line in (root / "logs" / "audit.jsonl").read_text(encoding="utf-8").splitlines()
            ]
            file_events = [entry for entry in audit_entries if entry["tool"] == "create_file"]
            self.assertEqual(len(file_events), 3)
            self.assertTrue(
                all(entry["file_paths"] == {"path": "draft.txt"} for entry in file_events)
            )
            self.assertTrue(all("arguments" not in entry for entry in file_events))

    def test_conversation_error_detail_is_returned_to_the_user(self) -> None:
        class FailingConversation:
            def respond(self, _message, *, language, execute_tool):
                raise ConversationError("Ollama rejected the request: context length exceeded")

        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            brain = JarvisBrain(
                registry=build_default_registry(WorkspaceFileTools(root / "workspace")),
                policy=PermissionPolicy(),
                audit=AuditLogger(root / "audit.jsonl"),
                conversation=FailingConversation(),
            )
            result = brain.respond("what can you do", language=ConversationLanguage.ENGLISH)
            self.assertEqual(result, "Ollama rejected the request: context length exceeded")


if __name__ == "__main__":
    unittest.main()
