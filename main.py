"""Start the JARVIS command-line assistant."""

import os
from collections.abc import Callable
from getpass import getpass

from config.settings import Settings
from core.brain import JarvisBrain
from core.provider_factory import create_conversation
from integrations.gmail import GmailConnector
from integrations.home_assistant import HomeAssistantConnector
from integrations.oauth import WindowsTokenVault
from integrations.slack import SlackConnector
from integrations.spotify import SpotifyConnector, WindowsDpapiTokenVault
from security.activation import ActivationError, OwnerActivationGate, OwnerCodeGate
from security.audit import AuditIntegrityError, AuditLogger
from security.permissions import PermissionPolicy, RiskLevel
from tools.computer_search import ComputerFileSearch
from tools.filesystem import WorkspaceFileTools
from tools.project_editor import ProjectFileTools, developer_mode_enabled
from tools.registry import Tool, ToolArguments, build_default_registry
from voice.audio_input import AudioInputError
from voice.session import VoiceSession
from voice.speech_output import SpeechOutputError
from voice.transcription import TranscriptionError
from voice.wake_listener import WakeWordError, WakeWordListener


def read_masked_code(prompt: str, key_reader: Callable[[], str] | None = None) -> str:
    """Read digits while displaying stars so terminal users can see key entry worked."""
    if key_reader is None:
        if os.name != "nt":
            return getpass(prompt)
        import msvcrt

        key_reader = msvcrt.getwch

    print(prompt, end="", flush=True)
    digits: list[str] = []
    while True:
        key = key_reader()
        if key in {"\r", "\n"}:
            print()
            return "".join(digits)
        if key == "\x03":
            print()
            raise KeyboardInterrupt
        if key in {"\b", "\x7f"}:
            if digits:
                digits.pop()
                print("\b \b", end="", flush=True)
            continue
        if key in {"\x00", "\xe0"}:
            key_reader()  # Discard the second byte of a Windows navigation key.
            continue
        if key.isascii() and key.isdigit() and len(digits) < 12:
            digits.append(key)
            print("*", end="", flush=True)


def confirm_action(
    tool: Tool,
    arguments: ToolArguments,
    project_tools: ProjectFileTools,
) -> bool:
    """Require direct approval for this action after startup owner verification."""

    if tool.name in {"delete_file", "delete_personal_file"}:
        location = "personal" if tool.name == "delete_personal_file" else "workspace"
        print(f"\nJARVIS wants to permanently delete {location} file: {arguments['path']}")
        if input("Confirm permanent deletion of this exact file? [y/N] ").strip().casefold() not in {"yes", "y"}:
            return False
    elif tool.name == "update_project_file":
        path = str(arguments["path"])
        print(f"\nJARVIS proposes a tested patch for {path}.")
        print("The live project will not be changed. Unit tests run on a temporary copy before the diff is shown.")
        print("Tests execute as your Windows account and are not a security sandbox.")
        if input("Type PROPOSE to generate and test this patch: ").strip() != "PROPOSE":
            return False
    elif tool.name in {"create_file", "move_file", "create_personal_file", "copy_personal_file", "move_personal_file"}:
        if tool.name in {"create_file", "create_personal_file"}:
            content = arguments["content"]
            path = arguments["path"]
            area = "personal" if tool.name == "create_personal_file" else "workspace"
            print(f"\nJARVIS wants to create {area} file: {path}")
            print(f"UTF-8 content preview: {str(content)[:1_000]!r}")
            if input("Create this new file? [y/N] ").strip().casefold() not in {"yes", "y"}:
                return False
        else:
            verb = "copy" if tool.name == "copy_personal_file" else "move/rename"
            print(f"\nJARVIS wants to {verb} file {arguments['source']} -> {arguments['destination']}")
            if input("Continue? [y/N] ").strip().casefold() not in {"yes", "y"}:
                return False
    elif tool.risk_level == RiskLevel.CONTROLLED:
        print(f"\nJARVIS requests permission to {tool.description}")
        if tool.name == "launch_app":
            print(f"App: {arguments['app_name']}; search: {arguments['query']}")
        elif tool.name == "open_website":
            print(f"URL: {arguments['url']}")
        elif tool.name == "play_saved_track":
            print(f"Track: {arguments['track_title']} — {arguments['artist']}")
        elif tool.name in {"pdf_rotate", "pdf_merge", "pdf_add_text", "pdf_remove_text", "pdf_replace_text",
                          "word_create", "word_add_text", "word_replace_text", "word_remove_text"}:
            print(f"Document operation details: {dict(arguments)}")
        elif tool.name == "connect_spotify":
            print(f"Spotify scopes requested: {SpotifyConnector.SCOPES}")
        elif tool.name in {"connect_gmail", "connect_slack"}:
            scopes = GmailConnector.SCOPES if tool.name == "connect_gmail" else SlackConnector.SCOPES
            print(f"Requested account scopes: {scopes}")
        elif tool.name in {"gmail_send", "gmail_draft"}:
            print(
                f"To: {arguments['to']}\nSubject: {arguments['subject']}\n"
                f"Body:\n{arguments['body']}"
            )
        elif tool.name == "set_system_setting":
            print(f"Setting change: {arguments['setting']} -> {arguments['value']}")
        elif tool.name == "home_assistant_control":
            print(
                "Home Assistant change: "
                f"{arguments['entity_id']} / {arguments['action']} / {arguments['value'] or '(none)'}"
            )
        elif tool.name == "run_system_diagnostic":
            print(f"Allowlisted diagnostic command: {arguments['command']}")
        if input("Continue? [y/N] ").strip().casefold() not in {"yes", "y"}:
            return False
    elif tool.risk_level == RiskLevel.SENSITIVE:
        print(f"\nSensitive action requested: {tool.description}")
        if input("Type DELETE exactly to continue: ").strip() != "DELETE":
            return False

    return True


def load_local_environment() -> None:
    """Load ignored .env settings when python-dotenv is installed."""
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    load_dotenv()


def activate_owner(gate: OwnerActivationGate) -> bool:
    """Enroll on first launch, then require the same Windows account SID."""
    try:
        if not gate.is_enrolled():
            print("First launch: enroll this Windows account as the JARVIS owner.")
            if input("Type ENROLL to continue: ").strip() != "ENROLL":
                print("JARVIS activation cancelled.")
                return False
            gate.enroll_current_user()
        if not gate.is_current_owner():
            print("JARVIS is enrolled to a different Windows account.")
            return False
    except (ActivationError, OSError) as exc:
        print(f"JARVIS could not verify the Windows account: {exc}")
        return False
    return True


def activate_owner_code(gate: OwnerCodeGate) -> bool:
    """Enroll once or verify the owner code once per JARVIS process launch."""
    if not gate.is_enrolled():
        print("Set a private 6–12 digit owner code. JARVIS stores only a salted verifier.")
        try:
            first = read_masked_code("New owner code (6–12 digits): ")
            second = read_masked_code("Enter it again: ")
            if first != second:
                print("The codes did not match. JARVIS will not start.")
                return False
            gate.enroll(first)
        except (ActivationError, OSError, EOFError, KeyboardInterrupt) as exc:
            print(f"Owner code enrollment failed: {exc}")
            return False
        return True

    try:
        supplied = read_masked_code("Enter owner code to activate JARVIS (once per launch): ")
        if gate.verify(supplied):
            return True
        print("Owner code did not match. JARVIS will not start.")
        return False
    except (ActivationError, OSError, EOFError, KeyboardInterrupt) as exc:
        print(f"JARVIS could not verify the owner code: {exc}")
        return False


def run_voice_chat(
    brain: JarvisBrain,
    approval_factory: Callable[[str], Callable[[Tool, ToolArguments], bool]],
) -> None:
    """Run a manual push-to-talk loop; the mic closes after every short turn."""
    session = VoiceSession(
        lambda transcript, language: brain.respond(
            transcript,
            language=language,
            confirm_action=approval_factory(transcript),
        )
    )
    print("Voice chat is ready in English and Hindi.")
    print("Each turn records for up to 8 seconds after you press Enter; type 'back' to return.")
    try:
        while True:
            try:
                action = input("Press Enter to speak, or type back: ").strip().casefold()
            except (EOFError, KeyboardInterrupt):
                print("\nLeaving voice chat.")
                break
            if action in {"back", "exit", "quit"}:
                break
            if action:
                print("Press Enter to record, or type back to return to text mode.")
                continue

            print("Listening now. Speak in English or Hindi.")
            try:
                turn = session.run_once(duration_seconds=8)
            except (AudioInputError, TranscriptionError, SpeechOutputError) as exc:
                print(f"Voice error: {exc}")
                break
            if turn.transcript:
                label = "Hindi" if turn.language.value == "hi" else "English"
                print(f"You ({label}): {turn.transcript}")
            print(f"JARVIS: {turn.response}")
    finally:
        session.close()


def run_handsfree_chat(
    brain: JarvisBrain,
    approval_factory: Callable[[str], Callable[[Tool, ToolArguments], bool]],
) -> None:
    """Keep a local wake-word detector active and process each request normally."""
    listener = WakeWordListener()
    session = VoiceSession(
        lambda transcript, language: brain.respond(
            transcript,
            language=language,
            confirm_action=approval_factory(transcript),
        )
    )
    print('Hands-free mode active. Say "Hey Jarvis", pause briefly, then speak your request.')
    print("Press Ctrl+C to stop. Wake phrase detection is not voice identity verification.")
    try:
        while True:
            listener.wait_for_activation()
            print("JARVIS: I'm listening. Speak now.")
            try:
                turn = session.run_once(duration_seconds=8)
            except (AudioInputError, TranscriptionError, SpeechOutputError) as exc:
                print(f"Voice error: {exc}")
                break
            if turn.transcript:
                label = "Hindi" if turn.language.value == "hi" else "English"
                print(f"You ({label}): {turn.transcript}")
            print(f"JARVIS: {turn.response}")
    except (KeyboardInterrupt, EOFError):
        print("\nHands-free mode stopped.")
    except WakeWordError as exc:
        print(f"Hands-free voice error: {exc}")
    finally:
        session.close()


def main() -> None:
    import sys

    arguments = set(sys.argv[1:])
    if "--verify-audit" in arguments:
        load_local_environment()
        audit = AuditLogger(Settings.default().audit_log)
        try:
            verification = audit.verify()
        except AuditIntegrityError as exc:
            print(f"Audit verification failed: {exc}")
            raise SystemExit(1) from exc
        print(
            f"Audit chain verified: {verification.record_count} records, "
            f"{verification.chained_record_count} chained."
        )
        if verification.legacy_record_count:
            print(
                f"{verification.legacy_record_count} legacy record(s) predate hash chaining."
            )
        if verification.history_truncated:
            print("Audit history is truncated by legacy entries or rotation.")
        return
    if "--install-startup" in arguments:
        from desktop import set_startup_enabled

        set_startup_enabled(True)
        print("JARVIS will open at your next Windows sign-in.")
        return
    if "--remove-startup" in arguments:
        from desktop import set_startup_enabled

        set_startup_enabled(False)
        print("JARVIS was removed from Windows sign-in startup.")
        return
    if "--terminal" not in arguments:
        from desktop import run_desktop

        run_desktop()
        return

    load_local_environment()
    settings = Settings.default()
    owner_gate = OwnerActivationGate(settings.owner_record)
    if not activate_owner(owner_gate):
        return
    owner_code = OwnerCodeGate(settings.owner_code_record)
    if not activate_owner_code(owner_code):
        return

    file_tools = WorkspaceFileTools(settings.workspace_dir)
    project_tools = ProjectFileTools(
        settings.project_dir,
        settings.owner_record.parent / "proposals",
    )
    computer_search = ComputerFileSearch(
        workspace=settings.workspace_dir,
        progress=lambda message: print(f"\nJARVIS: {message}"),
    )
    spotify = SpotifyConnector(
        client_id=os.environ.get("SPOTIFY_CLIENT_ID"),
        token_vault=WindowsDpapiTokenVault(settings.spotify_token_record),
    )
    gmail = GmailConnector(
        client_id=os.environ.get("GMAIL_CLIENT_ID"),
        client_secret=os.environ.get("GMAIL_CLIENT_SECRET"),
        token_vault=WindowsTokenVault(settings.owner_record.parent / "gmail_token.json", "Gmail"),
    )
    slack = SlackConnector(
        client_id=os.environ.get("SLACK_CLIENT_ID"),
        client_secret=os.environ.get("SLACK_CLIENT_SECRET"),
        token_vault=WindowsTokenVault(settings.owner_record.parent / "slack_token.json", "Slack"),
    )
    home_assistant = HomeAssistantConnector.from_environment()
    developer_mode = developer_mode_enabled()
    registry = build_default_registry(
        file_tools,
        project_tools,
        computer_search,
        spotify,
        gmail,
        slack,
        developer_mode=developer_mode,
        home_assistant=home_assistant,
    )
    policy = PermissionPolicy()
    audit = AuditLogger(settings.audit_log)
    conversation, conversation_status = create_conversation(registry)
    brain = JarvisBrain(
        registry=registry,
        policy=policy,
        audit=audit,
        conversation=conversation,
    )

    def approval_for(_request_text: str) -> Callable[[Tool, ToolArguments], bool]:
        return lambda tool, arguments: confirm_action(tool, arguments, project_tools)

    print("JARVIS is ready. Type 'help', 'voice', 'handsfree', or 'exit'.")
    print(f"File workspace: {settings.workspace_dir}")
    print(f"Local audit log: {settings.audit_log}")
    print(f"Natural conversation: {conversation_status}")
    if home_assistant is not None:
        print("Home Assistant REST controls are enabled; every change requires confirmation.")
    if developer_mode:
        print("Developer-only patch mode is enabled. Proposals are tested and never applied live.")
    try:
        while True:
            try:
                request = input("You: ").strip()
            except (EOFError, KeyboardInterrupt):
                print("\nJARVIS: Session ended.")
                break

            if request.lower() in {"exit", "quit"}:
                print("JARVIS: Goodbye.")
                break
            if not request:
                continue
            if request.casefold() in {"voice", "start voice", "voice chat"}:
                if conversation is None:
                    print('JARVIS: Start the configured conversation model, then restart for voice chat. Type "help" for local commands.')
                    continue
                run_voice_chat(brain, approval_for)
                continue
            if request.casefold() in {"handsfree", "hands-free", "wake mode", "start handsfree"}:
                if conversation is None:
                    print('JARVIS: Start the configured conversation model, then restart. Type "help" for local commands.')
                    continue
                run_handsfree_chat(brain, approval_for)
                continue

            approval = approval_for(request)
            print(f"JARVIS: {brain.respond(request, confirm_action=approval)}")
    finally:
        close_conversation = getattr(conversation, "close", None)
        if callable(close_conversation):
            close_conversation()


if __name__ == "__main__":
    main()
