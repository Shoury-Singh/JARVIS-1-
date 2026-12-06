"""Request orchestration: conversation, permission checks, audit and tools."""

import threading
from collections.abc import Callable, Mapping

from core.conversation import ConversationBackend, ConversationError
from integrations.gmail import GmailError
from integrations.slack import SlackError
from integrations.spotify import SpotifyError
from security.audit import AuditLogger
from security.permissions import PermissionPolicy, RiskLevel
from tools.registry import Tool, ToolArguments, ToolRegistry
from voice.language import ConversationLanguage

from .intent import IntentName, IntentParser

ApprovalCallback = Callable[[Tool, ToolArguments], bool]


class JarvisBrain:
    """Coordinate requests while keeping model suggestions behind local policy."""

    def __init__(
        self,
        *,
        registry: ToolRegistry,
        policy: PermissionPolicy,
        audit: AuditLogger,
        conversation: ConversationBackend | None = None,
    ) -> None:
        self._registry = registry
        self._policy = policy
        self._audit = audit
        self._conversation = conversation
        self._parser = IntentParser()
        self._response_lock = threading.RLock()

    def respond(
        self,
        request: str,
        *,
        language: ConversationLanguage | None = None,
        confirm_action: ApprovalCallback | None = None,
        context: str | None = None,
    ) -> str:
        with self._response_lock:
            return self._respond_locked(
                request,
                language=language,
                confirm_action=confirm_action,
                context=context,
            )

    def _respond_locked(
        self,
        request: str,
        *,
        language: ConversationLanguage | None,
        confirm_action: ApprovalCallback | None,
        context: str | None,
    ) -> str:
        """Handle text or speech; model tool calls always re-enter local policy."""
        intent = self._parser.parse(request)
        asks_for_saved_music = any(
            marker in request.casefold()
            for marker in ("liked songs", "saved tracks", "saved songs", "my playlist", "playlist")
        )
        if intent.name == IntentName.PLAY_MUSIC and not asks_for_saved_music:
            # Route an ordinary song request to the working local Spotify search
            # fallback; do not ask for an API client setup unless the user asks.
            return self._execute_tool(
                "launch_app",
                {"app_name": "spotify", "query": intent.arguments["query"]},
                confirm_action=confirm_action,
            )
        if self._conversation is not None:
            selected_language = language or ConversationLanguage.from_text(request)
            try:
                def execute_tool(name: str, arguments: Mapping[str, object]) -> str:
                    return self._execute_tool(
                        name,
                        arguments,
                        confirm_action=confirm_action,
                    )

                if context is None:
                    return self._conversation.respond(
                        request,
                        language=selected_language,
                        execute_tool=execute_tool,
                    )
                return self._conversation.respond(
                    request,
                    language=selected_language,
                    execute_tool=execute_tool,
                    context=context,
                )
            except ConversationError as exc:
                return str(exc)

        if intent.name == IntentName.UNKNOWN:
            return (
                "Natural conversation is unavailable. Check the configured model backend and "
                ".env settings, or type 'help' for supported commands."
            )
        return self._execute_tool(
            intent.name.value,
            intent.arguments,
            confirm_action=confirm_action,
        )

    def _execute_tool(
        self,
        tool_name: str,
        arguments: Mapping[str, object],
        *,
        confirm_action: ApprovalCallback | None,
    ) -> str:
        try:
            tool = self._registry.get(tool_name)
        except KeyError:
            return "That tool is not registered, so I did not run it."

        try:
            tool.validate_arguments(arguments)
        except (TypeError, ValueError):
            return self._record_denial(
                tool,
                "Tool arguments did not match its registered schema.",
                arguments=arguments,
            )

        approved = False
        if tool.risk_level > RiskLevel.SAFE:
            if confirm_action is not None:
                try:
                    approved = confirm_action(tool, arguments)
                except (EOFError, KeyboardInterrupt, OSError, ValueError):
                    approved = False
            if not approved:
                return self._record_denial(
                    tool,
                    "User declined or did not complete confirmation.",
                    arguments=arguments,
                )

        decision = self._policy.check(tool.risk_level, approved=approved)
        if not decision.allowed:
            return self._record_denial(tool, decision.reason, arguments=arguments)

        # Fail closed: a successful audit write is required before execution.
        try:
            self._audit.record(
                event="tool_execution",
                tool_name=tool.name,
                risk_level=tool.risk_level.name.lower(),
                outcome="started",
                arguments=arguments,
            )
        except OSError:
            return "I can't safely run the tool because the local audit log is unavailable."

        try:
            result = tool.run(arguments)
            if not isinstance(result, str):
                raise TypeError("Tool result must be text.")
        except (SpotifyError, GmailError, SlackError, ValueError) as exc:
            self._record_outcome(
                tool,
                "failed",
                type(exc).__name__,
                arguments=arguments,
            )
            return str(exc)
        except Exception as exc:
            self._record_outcome(
                tool,
                "failed",
                type(exc).__name__,
                arguments=arguments,
            )
            return "I couldn't complete that safely. Check the path and try again."

        if not self._record_outcome(tool, "succeeded", arguments=arguments):
            return "The action ran, but completion could not be recorded. Please verify the result."
        return result

    def _record_denial(
        self,
        tool: Tool,
        reason: str,
        *,
        arguments: Mapping[str, object] | None = None,
    ) -> str:
        try:
            self._audit.record(
                event="tool_authorization",
                tool_name=tool.name,
                risk_level=tool.risk_level.name.lower(),
                outcome="denied",
                detail=reason,
                arguments=arguments,
            )
        except OSError:
            return "I can't safely continue because the local audit log is unavailable."
        return f"I did not run {tool.name}: {reason}"

    def _record_outcome(
        self,
        tool: Tool,
        outcome: str,
        detail: str | None = None,
        *,
        arguments: Mapping[str, object] | None = None,
    ) -> bool:
        try:
            self._audit.record(
                event="tool_execution",
                tool_name=tool.name,
                risk_level=tool.risk_level.name.lower(),
                outcome=outcome,
                detail=detail,
                arguments=arguments,
            )
            return True
        except OSError:
            return False
