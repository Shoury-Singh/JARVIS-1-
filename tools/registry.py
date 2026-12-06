"""Typed registry of the explicitly available JARVIS capabilities."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import webbrowser
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from itertools import islice
from pathlib import Path
from types import MappingProxyType
from urllib.parse import quote, urlsplit

from core.workflows import WorkflowScheduler
from integrations.gmail import GmailConnector
from integrations.home_assistant import HomeAssistantConnector
from integrations.slack import SlackConnector
from integrations.spotify import SpotifyConnector
from security.permissions import RiskLevel
from tools.computer_search import ComputerFileSearch
from tools.filesystem import WorkspaceFileTools
from tools.pdf_tools import PdfTools
from tools.personal_files import PersonalFileTools
from tools.project_editor import ProjectFileTools
from tools.screen_context import ClipboardContext
from tools.system_commands import SystemCommands
from tools.system_info import SystemInfo
from tools.system_settings import SystemSettings
from tools.web_search import search_google
from tools.windows_automation import WindowsAutomation
from tools.word_tools import WordTools

ToolArguments = Mapping[str, object]
ToolFunction = Callable[[ToolArguments], str]


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    risk_level: RiskLevel
    run: ToolFunction
    allowed_arguments: frozenset[str] = field(default_factory=frozenset)
    argument_types: Mapping[str, type] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "allowed_arguments", frozenset(self.allowed_arguments))
        object.__setattr__(self, "argument_types", MappingProxyType(dict(self.argument_types)))

    def validate_arguments(self, arguments: ToolArguments) -> None:
        if not isinstance(arguments, Mapping):
            raise TypeError("Tool arguments must be a mapping.")
        unexpected = set(arguments) - self.allowed_arguments
        missing = self.allowed_arguments - set(arguments)
        if unexpected or missing:
            problems = []
            if missing:
                problems.append(f"missing: {', '.join(sorted(missing))}")
            if unexpected:
                problems.append(f"unexpected: {', '.join(sorted(unexpected))}")
            raise ValueError("Invalid tool arguments (" + "; ".join(problems) + ").")
        if set(self.argument_types) != self.allowed_arguments:
            raise ValueError("Tool argument type declarations do not match the allowed argument names.")
        for name, value in arguments.items():
            if type(value) is not self.argument_types[name]:
                raise TypeError(f"Tool argument '{name}' has an invalid type.")


class ToolRegistry:
    """Store and retrieve only explicitly registered tools."""

    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        if not tool.name or tool.name.strip() != tool.name:
            raise ValueError("Tool names must be non-empty and have no surrounding whitespace.")
        if not tool.description.strip():
            raise ValueError(f"Tool '{tool.name}' must have a description.")
        if set(tool.argument_types) != tool.allowed_arguments:
            raise ValueError(f"Tool '{tool.name}' must declare the type of every allowed argument.")
        if tool.name in self._tools:
            raise ValueError(f"Tool already registered: {tool.name}")
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool:
        try:
            return self._tools[name]
        except KeyError as exc:
            raise KeyError(f"Unknown tool: {name}") from exc

    def all(self) -> Mapping[str, Tool]:
        """Return a read-only view so callers cannot bypass registration."""
        return MappingProxyType(self._tools)

    def function_schemas(self) -> list[dict[str, object]]:
        """Create strict Responses API schemas from registered tool contracts."""
        descriptions = {
            ("list_files", "path"): "Folder path relative to the JARVIS workspace; use '.' for its root.",
            ("search_files", "query"): "Text to match against workspace file and folder names.",
            ("search_files", "path"): "Folder path relative to the JARVIS workspace; use '.' for its root.",
            ("search_computer_files", "query"): "File name or words from a name; matching ignores case and file extension.",
            ("search_computer_files", "scope"): "Use personal for the user's folders; use computer only when asked to search all local drives.",
            ("read_file", "path"): "Supported text-file path relative to the JARVIS workspace.",
            ("create_file", "path"): "New file path relative to the JARVIS workspace. Existing files are never overwritten.",
            ("create_file", "content"): "Text content for the new file, limited to 16 KB.",
            ("update_project_file", "path"): "Relative source path in core/, tools/, voice/, or README.md.",
            ("update_project_file", "content"): "Complete proposed UTF-8 file content, limited to 64 KB.",
            ("move_file", "source"): "Existing file path relative to the JARVIS workspace.",
            ("move_file", "destination"): "New destination path relative to the JARVIS workspace.",
            ("delete_file", "path"): "Existing file path relative to the JARVIS workspace.",
            ("launch_app", "app_name"): (
                "Exact installed app name or an absolute .exe path under standard Windows "
                "installation folders."
            ),
            ("launch_app", "query"): "Music title when app_name is spotify; otherwise use an empty string.",
            ("open_windows_settings", "page"): (
                "One of apps, bluetooth, display, network, personalization, privacy, sound, "
                "or windows_update."
            ),
            ("run_safe_powershell", "action"): (
                "One fixed read-only action: date_time, running_processes, running_services, "
                "or operating_system."
            ),
            ("click_window_control", "window_title"): (
                "Exact title of the active app window, as returned by inspect_active_window."
            ),
            ("click_window_control", "control_name"): (
                "Exact visible, non-destructive control name from inspect_active_window."
            ),
            ("type_window_text", "window_title"): "Exact active app window title from inspect_active_window.",
            ("type_window_text", "text"): (
                "At most 500 printable ASCII characters; no line breaks or shell window typing."
            ),
            ("press_navigation_key", "window_title"): (
                "Exact active app window title from inspect_active_window."
            ),
            ("press_navigation_key", "key"): (
                "One of tab, up, down, left, right, home, end, pageup, or pagedown."
            ),
            ("open_website", "url"): "HTTPS website URL. Other schemes are rejected.",
            ("spotify_search_saved_tracks", "query"): "Song title or artist name to match in the authenticated user's Spotify Liked Songs.",
            ("play_saved_track", "track_uri"): "Spotify track URI returned by the immediately preceding saved-track search.",
            ("play_saved_track", "track_title"): "Exact song title from the preceding search result.",
            ("play_saved_track", "artist"): "Exact artist name from the preceding search result.",
            ("search_web", "query"): "Search terms for a Google web search.",
            ("pdf_info", "path"): "Absolute PDF path inside the user's profile.",
            ("pdf_extract_text", "path"): "Absolute PDF path inside the user's profile.",
            ("pdf_rotate", "path"): "Absolute PDF path inside the user's profile.",
            ("pdf_rotate", "page"): "One-based page number to rotate.",
            ("pdf_rotate", "degrees"): "Clockwise rotation: 90, 180, or 270.",
            ("pdf_merge", "paths"): "Two to ten absolute PDF paths inside the user's profile, separated by |.",
            ("pdf_add_text", "path"): "Absolute PDF path inside the user's profile.",
            ("pdf_add_text", "page"): "One-based PDF page number.",
            ("pdf_add_text", "text"): "Text to add to the selected page.",
            ("pdf_add_text", "x"): "Horizontal position in PDF points from the left.",
            ("pdf_add_text", "y"): "Vertical position in PDF points from the bottom.",
            ("pdf_add_text", "font_size"): "Font size between 1 and 72 points.",
            ("pdf_remove_text", "path"): "Absolute PDF path inside the user's profile.",
            ("pdf_remove_text", "page"): "One-based PDF page number.",
            ("pdf_remove_text", "text"): "Exact selectable text to cover and remove.",
            ("pdf_replace_text", "path"): "Absolute PDF path inside the user's profile.",
            ("pdf_replace_text", "page"): "One-based PDF page number.",
            ("pdf_replace_text", "text"): "Exact selectable text to replace.",
            ("pdf_replace_text", "replacement"): "Replacement text.",
            ("word_info", "path"): "Absolute .docx path inside the user's profile.",
            ("word_extract_text", "path"): "Absolute .docx path inside the user's profile.",
            ("word_create", "path"): "Absolute or profile-relative new .docx path.",
            ("word_create", "text"): "Initial text for the new Word document.",
            ("word_add_text", "path"): "Absolute .docx path inside the user's profile.",
            ("word_add_text", "text"): "Paragraph text to append.",
            ("word_replace_text", "path"): "Absolute .docx path inside the user's profile.",
            ("word_replace_text", "old_text"): "Exact text to replace.",
            ("word_replace_text", "new_text"): "Replacement text.",
            ("word_remove_text", "path"): "Absolute .docx path inside the user's profile.",
            ("word_remove_text", "text"): "Exact text to remove.",
            ("gmail_search", "query"): "Gmail search query. Returns at most eight message headers.",
            ("gmail_read", "message_id"): "Message ID from the immediately preceding Gmail search.",
            ("gmail_draft", "to"): "Recipient email address or comma-separated list.",
            ("gmail_draft", "subject"): "Email subject line.",
            ("gmail_draft", "body"): "Plain-text email body, up to 20,000 characters.",
            ("gmail_send", "to"): "Recipient email address or comma-separated list.",
            ("gmail_send", "subject"): "Email subject line.",
            ("gmail_send", "body"): "Plain-text email body, up to 20,000 characters.",
            ("slack_search", "query"): "Search query for messages visible to the authorized Slack user.",
            ("get_system_setting", "setting"): "One of theme, volume, mute, or brightness.",
            ("set_system_setting", "setting"): "One of theme, volume, mute, or brightness.",
            ("set_system_setting", "value"): "Theme light/dark, volume/brightness percentage 0–100, or mute on/off.",
            ("list_personal_files", "path"): "Absolute path to a folder in the user's profile, such as Downloads or Documents.",
            ("read_personal_file", "path"): "Absolute path to a UTF-8 text file in the user's profile.",
            ("create_personal_file", "path"): "New absolute file path inside the user's profile; existing files are never overwritten.",
            ("create_personal_file", "content"): "Text content for the new file, up to 1 MB.",
            ("copy_personal_file", "source"): "Existing absolute file path inside the user's profile.",
            ("copy_personal_file", "destination"): "New absolute destination path inside the user's profile.",
            ("move_personal_file", "source"): "Existing absolute file path inside the user's profile.",
            ("move_personal_file", "destination"): "New absolute destination path inside the user's profile.",
            ("delete_personal_file", "path"): "Exact absolute path of one file inside the user's profile to permanently delete.",
            ("schedule_workflow", "name"): "Short name for this recurring workflow.",
            ("schedule_workflow", "steps"): "One explicit user instruction per line; 1–8 lines, each at most 500 characters.",
            ("schedule_workflow", "interval_minutes"): "Whole-number interval in minutes, from 1 to 43,200.",
            ("pause_workflow", "workflow_id"): "ID returned when the workflow was scheduled.",
            ("resume_workflow", "workflow_id"): "ID of the paused workflow.",
            ("run_workflow_now", "workflow_id"): "ID of the enabled workflow to run immediately.",
            ("remove_workflow", "workflow_id"): "ID of the workflow to remove permanently.",
            ("home_assistant_list_entities", "domain"): (
                "all, light, switch, fan, climate, scene, script, or automation."
            ),
            ("home_assistant_get_state", "entity_id"): "Exact entity ID from the Home Assistant entity list.",
            ("home_assistant_control", "entity_id"): "Exact entity ID from the Home Assistant entity list.",
            ("home_assistant_control", "action"): "Allowed action for that entity's domain.",
            ("home_assistant_control", "value"): "Empty for simple actions; an allowed HVAC mode or temperature otherwise.",
        }
        type_names = {str: "string"}
        schemas: list[dict[str, object]] = []
        for tool in self._tools.values():
            properties = {
                argument: {
                    "type": type_names[expected_type],
                    "description": descriptions.get((tool.name, argument), argument),
                }
                for argument, expected_type in tool.argument_types.items()
            }
            schemas.append(
                {
                    "type": "function",
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": {
                        "type": "object",
                        "properties": properties,
                        "required": sorted(tool.allowed_arguments),
                        "additionalProperties": False,
                    },
                    "strict": True,
                }
            )
        return schemas


def build_default_registry(
    file_tools: WorkspaceFileTools,
    project_tools: ProjectFileTools | None = None,
    computer_search: ComputerFileSearch | None = None,
    spotify: SpotifyConnector | None = None,
    gmail: GmailConnector | None = None,
    slack: SlackConnector | None = None,
    system_settings: SystemSettings | None = None,
    developer_mode: bool = False,
    workflow_scheduler: WorkflowScheduler | None = None,
    home_assistant: HomeAssistantConnector | None = None,
) -> ToolRegistry:
    """Create the built-in registry, including bounded file and app tools."""
    registry = ToolRegistry()
    registry.register(
        Tool(
            name="help",
            description="List the commands available in this starter version.",
            risk_level=RiskLevel.OBSERVE,
            run=lambda _arguments: (
                "Available commands: help, time, list files, find file <name>, "
                "read file <path>, create file <path> with content <text>, "
                "move file <source> to <destination>, delete file <path>, "
                "play music <title> on Spotify, open app <exact installed name>, "
                "open website <https URL>, connect/search Spotify, connect/search/read Gmail, "
                "create Gmail drafts or send email with approval, connect and search Slack read-only, "
                "read or adjust Windows theme/volume/mute/brightness with approval, "
                "run approved system diagnostics and fixed read-only PowerShell queries, "
                "inspect or operate the active Windows UI with approval, read the clipboard with approval, "
                "open approved Windows Settings pages, Google search, PDF inspection/editing/rotation/merge, "
                "Word inspection/editing/create, "
                "personal file list/read/create/copy/move/delete, and system status."
                + (
                    (" Scheduled workflows are available in the desktop app." if workflow_scheduler else "")
                    + (
                        " Home Assistant controls are configured."
                        if home_assistant is not None
                        else ""
                    )
                )
            ),
        )
    )
    registry.register(
        Tool(
            name="time",
            description="Show the computer's local date and time.",
            risk_level=RiskLevel.OBSERVE,
            run=lambda _arguments: datetime.now().astimezone().strftime(
                "%A, %B %d, %Y at %I:%M:%S %p %Z"
            ),
        )
    )
    file_tool_specs = (
        Tool("list_files", "List items in an approved workspace folder.", RiskLevel.OBSERVE, file_tools.list_files, frozenset({"path"}), {"path": str}),
        Tool("search_files", "Search workspace file and folder names.", RiskLevel.OBSERVE, file_tools.search_files, frozenset({"query", "path"}), {"query": str, "path": str}),
        Tool("read_file", "Read a supported text file from the workspace.", RiskLevel.OBSERVE, file_tools.read_file, frozenset({"path"}), {"path": str}),
        Tool("create_file", "Create a new text file in the workspace without overwriting.", RiskLevel.CONTROLLED, file_tools.create_file, frozenset({"path", "content"}), {"path": str, "content": str}),
        Tool("move_file", "Move or rename one workspace file without overwriting.", RiskLevel.CONTROLLED, file_tools.move_file, frozenset({"source", "destination"}), {"source": str, "destination": str}),
        Tool("delete_file", "Permanently delete one workspace file.", RiskLevel.SENSITIVE, file_tools.delete_file, frozenset({"path"}), {"path": str}),
    )
    for tool in file_tool_specs:
        registry.register(tool)

    if workflow_scheduler is not None:
        registry.register(
            Tool(
                "schedule_workflow",
                "Schedule a bounded multi-step routine to run repeatedly while the JARVIS desktop "
                "session is active. Provide one explicit instruction per line and an interval in minutes. "
                "Each controlled or sensitive action will ask the user for approval.",
                RiskLevel.CONTROLLED,
                lambda arguments: _schedule_workflow(workflow_scheduler, arguments),
                frozenset({"name", "steps", "interval_minutes"}),
                {"name": str, "steps": str, "interval_minutes": str},
            )
        )
        registry.register(
            Tool(
                "list_workflows",
                "List saved workflow names, IDs, intervals, and run status.",
                RiskLevel.OBSERVE,
                lambda _arguments: _list_workflows(workflow_scheduler),
            )
        )
        for name, description, method in (
            ("pause_workflow", "Pause one saved scheduled workflow.", workflow_scheduler.pause),
            ("resume_workflow", "Resume one paused scheduled workflow.", workflow_scheduler.resume),
            (
                "run_workflow_now",
                "Run one enabled scheduled workflow in the background immediately.",
                workflow_scheduler.run_now,
            ),
            (
                "remove_workflow",
                "Permanently remove one saved scheduled workflow.",
                workflow_scheduler.remove,
            ),
        ):
            registry.register(
                Tool(
                    name,
                    description,
                    RiskLevel.CONTROLLED,
                    lambda arguments, method=method: (
                        f"Workflow {method(str(arguments['workflow_id'])).workflow_id} updated."
                    ),
                    frozenset({"workflow_id"}),
                    {"workflow_id": str},
                )
            )

    personal = PersonalFileTools()
    personal_specs = (
        Tool("list_personal_files", "List ordinary items in a folder inside the user's profile.", RiskLevel.OBSERVE, personal.list_files, frozenset({"path"}), {"path": str}),
        Tool("read_personal_file", "Read a supported UTF-8 text file inside the user's profile.", RiskLevel.OBSERVE, personal.read_file, frozenset({"path"}), {"path": str}),
        Tool("create_personal_file", "Create a new profile file without overwriting an existing file.", RiskLevel.CONTROLLED, personal.create_file, frozenset({"path", "content"}), {"path": str, "content": str}),
        Tool("copy_personal_file", "Copy one profile file to a new profile path without overwriting.", RiskLevel.CONTROLLED, personal.copy_file, frozenset({"source", "destination"}), {"source": str, "destination": str}),
        Tool("move_personal_file", "Move or rename one profile file without overwriting the destination.", RiskLevel.CONTROLLED, personal.move_file, frozenset({"source", "destination"}), {"source": str, "destination": str}),
        Tool("delete_personal_file", "Permanently delete one non-hidden file inside the user's profile; never deletes folders.", RiskLevel.SENSITIVE, personal.delete_file, frozenset({"path"}), {"path": str}),
    )
    for tool in personal_specs:
        registry.register(tool)

    registry.register(Tool(
        "search_web", "Search Google and return titles, links, and short snippets.",
        RiskLevel.OBSERVE, search_google, frozenset({"query"}), {"query": str},
    ))
    pdf_tools = PdfTools()
    for spec in (
        Tool("pdf_info", "Read page count and metadata from a PDF in the user's profile.", RiskLevel.OBSERVE, pdf_tools.info, frozenset({"path"}), {"path": str}),
        Tool("pdf_extract_text", "Extract selectable text from a PDF in the user's profile.", RiskLevel.OBSERVE, pdf_tools.extract, frozenset({"path"}), {"path": str}),
        Tool("pdf_rotate", "Rotate one PDF page and save a separate copy; never replace the original.", RiskLevel.CONTROLLED, pdf_tools.rotate, frozenset({"path", "page", "degrees"}), {"path": str, "page": str, "degrees": str}),
        Tool("pdf_merge", "Merge 2–10 PDFs into a new file beside the first; never replace originals.", RiskLevel.CONTROLLED, pdf_tools.merge, frozenset({"paths"}), {"paths": str}),
        Tool("pdf_add_text", "Add text to a PDF page and save a separate edited copy.", RiskLevel.CONTROLLED, pdf_tools.add_text, frozenset({"path", "page", "text", "x", "y", "font_size"}), {"path": str, "page": str, "text": str, "x": str, "y": str, "font_size": str}),
        Tool("pdf_remove_text", "Cover exact selectable text on one PDF page and save a separate copy.", RiskLevel.CONTROLLED, pdf_tools.remove_text, frozenset({"path", "page", "text"}), {"path": str, "page": str, "text": str}),
        Tool("pdf_replace_text", "Cover exact selectable text on one PDF page and place replacement text, saving a separate copy.", RiskLevel.CONTROLLED, pdf_tools.replace_text, frozenset({"path", "page", "text", "replacement"}), {"path": str, "page": str, "text": str, "replacement": str}),
    ):
        registry.register(spec)

    word_tools = WordTools()
    for spec in (
        Tool("word_info", "Read Word document structure and a text preview.", RiskLevel.OBSERVE, word_tools.info, frozenset({"path"}), {"path": str}),
        Tool("word_extract_text", "Extract text from a Word .docx document.", RiskLevel.OBSERVE, word_tools.extract, frozenset({"path"}), {"path": str}),
        Tool("word_create", "Create a new .docx document in the user's profile.", RiskLevel.CONTROLLED, word_tools.create, frozenset({"path", "text"}), {"path": str, "text": str}),
        Tool("word_add_text", "Append a paragraph to a Word document and save a separate copy.", RiskLevel.CONTROLLED, word_tools.add_text, frozenset({"path", "text"}), {"path": str, "text": str}),
        Tool("word_replace_text", "Replace exact text in a Word document and save a separate copy.", RiskLevel.CONTROLLED, word_tools.replace_text, frozenset({"path", "old_text", "new_text"}), {"path": str, "old_text": str, "new_text": str}),
        Tool("word_remove_text", "Remove exact text from a Word document and save a separate copy.", RiskLevel.CONTROLLED, word_tools.remove_text, frozenset({"path", "text"}), {"path": str, "text": str}),
    ):
        registry.register(spec)

    file_search = computer_search or ComputerFileSearch(workspace=file_tools.root)
    registry.register(
        Tool(
            "search_computer_files",
            "Search file names in the user's personal folders, including Downloads, Documents, Desktop, Pictures, and OneDrive. Use scope 'computer' only when the user explicitly asks to search the whole computer; that scans accessible fixed drives, skips hidden/system/cache folders, and is capped at 250,000 entries or 45 seconds. Reads names and file sizes only, never file contents.",
            RiskLevel.OBSERVE,
            file_search.search,
            frozenset({"query", "scope"}),
            {"query": str, "scope": str},
        )
    )

    if developer_mode and project_tools is not None:
        registry.register(
            Tool(
                "update_project_file",
                "Prepare a source patch in an approved feature area without editing the live project. "
                "Runs the complete unit-test suite on a temporary copy before returning any diff. "
                "Tests execute as the developer account and are not a security sandbox.",
                RiskLevel.SENSITIVE,
                project_tools.update_file,
                frozenset({"path", "content"}),
                {"path": str, "content": str},
            )
        )

    registry.register(
        Tool(
            "launch_app",
            "Launch Spotify search, an exact installed app or UWP Start app, or an executable under standard Windows app-install folders. No arguments or shell.",
            RiskLevel.CONTROLLED,
            _launch_app,
            frozenset({"app_name", "query"}),
            {"app_name": str, "query": str},
        )
    )
    registry.register(
        Tool(
            "open_windows_settings",
            "Open one fixed, allowlisted Windows Settings page after approval.",
            RiskLevel.CONTROLLED,
            _open_windows_settings,
            frozenset({"page"}),
            {"page": str},
        )
    )
    registry.register(
        Tool(
            "open_website",
            "Open an HTTPS URL in the default browser; non-HTTPS schemes are rejected.",
            RiskLevel.CONTROLLED,
            _open_website,
            frozenset({"url"}),
            {"url": str},
        )
    )
    if spotify is not None:
        registry.register(
            Tool(
                "connect_spotify",
                "Connect the owner's Spotify account using a local OAuth PKCE browser consent flow. Requests only saved-library read and player read/control scopes.",
                RiskLevel.CONTROLLED,
                spotify.connect,
            )
        )
        registry.register(
            Tool(
                "spotify_search_saved_tracks",
                "Search the authenticated owner's Spotify Liked Songs for a title or artist. Read-only. Ask which track if multiple matches are returned.",
                RiskLevel.OBSERVE,
                spotify.search_saved_tracks,
                frozenset({"query"}),
                {"query": str},
            )
        )
        registry.register(
            Tool(
                "play_saved_track",
                "Play one exact track URI from the immediately preceding Spotify saved-track search. Requires user approval and the owner code.",
                RiskLevel.CONTROLLED,
                spotify.play_saved_track,
                frozenset({"track_uri", "track_title", "artist"}),
                {"track_uri": str, "track_title": str, "artist": str},
            )
        )
    if gmail is not None:
        registry.register(
            Tool(
                "connect_gmail",
                "Connect Gmail with Google OAuth using Gmail read-only and compose scopes.",
                RiskLevel.CONTROLLED,
                gmail.connect,
            )
        )
        registry.register(
            Tool(
                "gmail_search",
                "Search Gmail messages and return a small set of matching headers. Read-only.",
                RiskLevel.OBSERVE,
                gmail.search,
                frozenset({"query"}),
                {"query": str},
            )
        )
        registry.register(
            Tool(
                "gmail_read",
                "Read the body of a message returned by the immediately preceding Gmail search.",
                RiskLevel.OBSERVE,
                gmail.read,
                frozenset({"message_id"}),
                {"message_id": str},
            )
        )
        for name, description, method in (
            ("gmail_draft", "Create a Gmail draft after explicit approval.", gmail.create_draft),
            ("gmail_send", "Send one plain-text Gmail message after explicit approval.", gmail.send),
        ):
            registry.register(
                Tool(
                    name,
                    description,
                    RiskLevel.CONTROLLED,
                    method,
                    frozenset({"to", "subject", "body"}),
                    {"to": str, "subject": str, "body": str},
                )
            )
    if slack is not None:
        registry.register(
            Tool(
                "connect_slack",
                "Connect Slack using OAuth with the user-only search:read scope.",
                RiskLevel.CONTROLLED,
                slack.connect,
            )
        )
        registry.register(
            Tool(
                "slack_search",
                "Search messages visible to the authorized Slack user. Read-only.",
                RiskLevel.OBSERVE,
                slack.search,
                frozenset({"query"}),
                {"query": str},
            )
        )

    settings_tools = system_settings or SystemSettings()
    registry.register(
        Tool(
            "get_system_setting",
            "Read the current Windows theme, volume, mute state, or display brightness.",
            RiskLevel.OBSERVE,
            settings_tools.get,
            frozenset({"setting"}),
            {"setting": str},
        )
    )
    registry.register(
        Tool(
            "set_system_setting",
            "Change the Windows theme, volume, mute state, or display brightness after approval.",
            RiskLevel.CONTROLLED,
            settings_tools.set,
            frozenset({"setting", "value"}),
            {"setting": str, "value": str},
        )
    )
    registry.register(
        Tool(
            "get_system_status",
            "Read current CPU load, memory use, and battery status. This is read-only.",
            RiskLevel.OBSERVE,
            SystemInfo().get_status,
        )
    )
    registry.register(
        Tool(
            "run_system_diagnostic",
            "Run one fixed, read-only Windows diagnostic command without arguments or a shell. "
            "Every command requires direct approval.",
            RiskLevel.CONTROLLED,
            SystemCommands().run_diagnostic,
            frozenset({"command"}),
            {"command": str},
        )
    )
    system_commands = SystemCommands()
    registry.register(
        Tool(
            "run_safe_powershell",
            (
                "Run one fixed, read-only PowerShell query from a strict allowlist. It accepts no "
                "command text, arguments, or scripts and requires approval."
            ),
            RiskLevel.CONTROLLED,
            system_commands.run_safe_powershell,
            frozenset({"action"}),
            {"action": str},
        )
    )
    clipboard = ClipboardContext()
    registry.register(
        Tool(
            "read_clipboard",
            (
                "Read at most 4,000 characters of clipboard text after approval. Clipboard "
                "contents may be private."
            ),
            RiskLevel.CONTROLLED,
            clipboard.read,
        )
    )
    windows_automation = WindowsAutomation()
    registry.register(
        Tool(
            "inspect_active_window",
            (
                "Read the active app window title and up to 40 visible control names after "
                "approval; "
                "it does not read field contents."
            ),
            RiskLevel.CONTROLLED,
            windows_automation.inspect_active_window,
        )
    )
    registry.register(
        Tool(
            "click_window_control",
            (
                "Click one exact visible, non-destructive named control in the active app window. "
                "Requires approval; destructive control names are blocked."
            ),
            RiskLevel.CONTROLLED,
            windows_automation.click_control,
            frozenset({"window_title", "control_name"}),
            {"window_title": str, "control_name": str},
        )
    )
    registry.register(
        Tool(
            "type_window_text",
            (
                "Type up to 500 printable ASCII characters into the focused non-shell app window "
                "named in the request. No line breaks. Requires approval."
            ),
            RiskLevel.CONTROLLED,
            windows_automation.type_text,
            frozenset({"window_title", "text"}),
            {"window_title": str, "text": str},
        )
    )
    registry.register(
        Tool(
            "press_navigation_key",
            (
                "Press one approved navigation key in the named active app window. Enter, delete, "
                "shortcuts, and command keys are not available. Requires approval."
            ),
            RiskLevel.CONTROLLED,
            windows_automation.press_navigation_key,
            frozenset({"window_title", "key"}),
            {"window_title": str, "key": str},
        )
    )
    if home_assistant is not None:
        registry.register(
            Tool(
                "home_assistant_list_entities",
                "List supported Home Assistant lights, switches, fans, climate entities, scenes, "
                "scripts, and automations. No controls are changed.",
                RiskLevel.OBSERVE,
                home_assistant.list_entities,
                frozenset({"domain"}),
                {"domain": str},
            )
        )
        registry.register(
            Tool(
                "home_assistant_get_state",
                "Read the current state of one supported Home Assistant entity.",
                RiskLevel.OBSERVE,
                home_assistant.get_state,
                frozenset({"entity_id"}),
                {"entity_id": str},
            )
        )
        registry.register(
            Tool(
                "home_assistant_control",
                "Control one allowlisted Home Assistant light, switch, fan, climate entity, scene, "
                "script, or automation. Every control requires direct user approval.",
                RiskLevel.CONTROLLED,
                home_assistant.control,
                frozenset({"entity_id", "action", "value"}),
                {"entity_id": str, "action": str, "value": str},
            )
        )
    return registry


def _launch_app(arguments: ToolArguments) -> str:
    requested_app = str(arguments["app_name"]).strip()
    app = requested_app.casefold()
    query = str(arguments["query"]).strip()
    blocked_executables = {
        "cmd",
        "cmd.exe",
        "cscript",
        "cscript.exe",
        "powershell",
        "powershell.exe",
        "pwsh",
        "pwsh.exe",
        "rundll32",
        "rundll32.exe",
        "wscript",
        "wscript.exe",
    }
    if Path(requested_app).name.casefold() in blocked_executables:
        raise ValueError(
            "Command interpreters and script hosts cannot be launched through the app tool."
        )
    if app == "spotify":
        if not query or len(query) > 200:
            raise ValueError("Give a music title to search for in Spotify.")
        url = "https://open.spotify.com/search/" + quote(query, safe="")
        if os.name == "nt":
            try:
                os.startfile("spotify:search:" + quote(query, safe=""))  # type: ignore[attr-defined]
                return (
                    f"Opened Spotify search for {query!r}. Playback has not started. "
                    "Choose the track in Spotify."
                )
            except OSError:
                pass
        if not webbrowser.open(url, new=2):
            raise OSError("No browser could open Spotify search.")
        return (
            f"Opened Spotify web search for {query!r}. Playback has not started. "
            "Choose the track in Spotify."
        )
    if app.endswith(".exe") and ("/" in requested_app or "\\" in requested_app):
        return _launch_executable(requested_app)
    commands = {"calculator": "calc.exe", "notepad": "notepad.exe"}
    if app not in commands:
        if not app or len(app) > 80 or any(char in app for char in "\\/:\0"):
            raise ValueError(
                "Enter one installed application name without a path or command arguments."
            )
        executable = shutil.which(app)
        if executable:
            subprocess.Popen([executable], close_fds=True)
            return f"Opened installed app {Path(executable).stem}."
        if os.name == "nt":
            shortcut = _find_start_menu_shortcut(app)
            if shortcut is not None:
                os.startfile(str(shortcut))  # type: ignore[attr-defined]
                return f"Opened installed app {shortcut.stem}."
            app_id = _find_uwp_app_id(requested_app)
            if app_id is not None:
                explorer = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "explorer.exe"
                subprocess.Popen(
                    [str(explorer), rf"shell:AppsFolder\{app_id}"],
                    close_fds=True,
                    shell=False,
                )
                return f"Opened UWP app {requested_app!r}."
        raise ValueError(
            "JARVIS could not find that app by its installed command, Start menu shortcut, "
            "or UWP app name."
        )
    if os.name != "nt":
        raise ValueError("Calculator and Notepad launching are supported on Windows only.")
    subprocess.Popen([commands[app]], close_fds=True)
    return f"Opened {app.title()}."


_WINDOWS_SETTINGS_PAGES = {
    "apps": "appsfeatures",
    "bluetooth": "bluetooth",
    "display": "display",
    "network": "network",
    "personalization": "personalization",
    "privacy": "privacy",
    "sound": "sound",
    "windows_update": "windowsupdate",
}


def _open_windows_settings(arguments: ToolArguments) -> str:
    page = str(arguments["page"]).strip().casefold()
    target = _WINDOWS_SETTINGS_PAGES.get(page)
    if target is None:
        raise ValueError(
            "That page is not allowlisted. Choose apps, bluetooth, display, network, "
            "personalization, privacy, sound, or windows_update."
        )
    if os.name != "nt":
        raise OSError("Windows Settings pages are available only on Windows.")
    os.startfile(f"ms-settings:{target}")  # type: ignore[attr-defined]
    return f"Opened Windows Settings: {page.replace('_', ' ')}."


def _launch_executable(requested_path: str) -> str:
    if os.name != "nt":
        raise OSError("Executable launching is available only on Windows.")
    candidate = Path(requested_path)
    if not candidate.is_absolute() or candidate.suffix.casefold() != ".exe":
        raise ValueError(
            "Provide an absolute .exe path in a standard Windows app-install folder."
        )
    try:
        resolved = candidate.resolve(strict=True)
    except OSError as exc:
        raise ValueError("JARVIS could not find that executable.") from exc
    if candidate.is_symlink() or not resolved.is_file():
        raise ValueError("Only ordinary installed executable files can be launched.")
    roots = [
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")),
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")),
        Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "Programs",
        Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32",
    ]
    if not any(_is_relative_to(resolved, root) for root in roots):
        raise ValueError(
            "Executable paths are limited to Program Files, LocalAppData\\Programs, "
            "and System32."
        )
    subprocess.Popen([str(resolved)], close_fds=True, shell=False)
    return f"Opened installed app {resolved.stem}."


def _find_uwp_app_id(app_name: str) -> str | None:
    if os.name != "nt":
        return None
    apps = SystemCommands().find_start_apps()
    matches = {
        row["AppID"]
        for row in apps
        if row["Name"].casefold() == app_name.casefold()
        and re.fullmatch(r"[\w.! -]{1,300}", row["AppID"], flags=re.ASCII)
    }
    if len(matches) > 1:
        raise ValueError("More than one UWP app has that exact name; use its Start menu shortcut.")
    return next(iter(matches), None)


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root.resolve())
    except ValueError:
        return False
    return True


def _schedule_workflow(
    scheduler: WorkflowScheduler,
    arguments: ToolArguments,
) -> str:
    workflow = scheduler.add(
        name=str(arguments["name"]),
        steps=str(arguments["steps"]),
        interval_minutes=str(arguments["interval_minutes"]),
    )
    return (
        f"Scheduled {workflow.name!r} (ID {workflow.workflow_id}) every "
        f"{workflow.interval_minutes} minutes while this desktop session is active."
    )


def _list_workflows(scheduler: WorkflowScheduler) -> str:
    workflows = scheduler.list()
    if not workflows:
        return "There are no scheduled workflows."
    return "\n".join(
        f"{workflow.name} (ID {workflow.workflow_id}): "
        f"{'enabled' if workflow.enabled else 'paused'}, every {workflow.interval_minutes} minutes, "
        f"last status: {workflow.last_status or 'not run'}"
        for workflow in workflows
    )


def _find_start_menu_shortcut(app_name: str) -> Path | None:
    """Find an exact app-name shortcut in standard Windows Start menu folders."""
    roots = tuple(
        Path(os.environ[key]) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
        for key in ("APPDATA", "PROGRAMDATA")
        if os.environ.get(key)
    )
    for root in roots:
        if not root.is_dir():
            continue
        for shortcut in islice(root.rglob("*.lnk"), 2_000):
            if not shortcut.is_symlink() and shortcut.stem.casefold() == app_name.casefold():
                return shortcut
    return None


def _open_website(arguments: ToolArguments) -> str:
    url = str(arguments["url"]).strip()
    parsed = urlsplit(url)
    if parsed.scheme.casefold() != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Use a valid HTTPS URL without embedded credentials.")
    if len(url) > 2_048:
        raise ValueError("The URL is too long.")
    if not webbrowser.open(url, new=2):
        raise OSError("No browser could open that page.")
    return f"Opened {parsed.hostname} in your default browser."
