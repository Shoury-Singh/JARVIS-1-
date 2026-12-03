"""Request orchestration: parse intent, authorize, validate and execute."""

from security.audit import AuditLogger
from security.permissions import PermissionPolicy
from tools.registry import ToolRegistry

from .intent import IntentName, IntentParser


class JarvisBrain:
    """Coordinate the request flow without granting text direct execution."""

    def __init__(
        self,
        *,
        registry: ToolRegistry,
        policy: PermissionPolicy,
        audit: AuditLogger,
    ) -> None:
        self._registry = registry
        self._policy = policy
        self._audit = audit
        self._parser = IntentParser()
        self._intent_tools = {
            IntentName.HELP: "help",
            IntentName.LOCAL_TIME: "time",
        }

    def respond(self, request: str) -> str:
        """Return a user-facing response for one text request."""
        intent = self._parser.parse(request)
        tool_name = self._intent_tools.get(intent.name)
        if tool_name is None:
            return "I don't know that request yet. Type 'help' to see what I can do."

        tool = self._registry.get(tool_name)
        decision = self._policy.check(tool.risk_level)
        if not decision.allowed:
            try:
                self._audit.record(
                    event="tool_authorization",
                    tool_name=tool.name,
                    risk_level=tool.risk_level.name.lower(),
                    outcome="denied",
                    detail=decision.reason,
                )
            except OSError:
                return "I can't safely continue because the local audit log is unavailable."
            return f"I can't do that yet: {decision.reason}"

        arguments: dict[str, object] = {}
        try:
            tool.validate_arguments(arguments)
        except (TypeError, ValueError):
            return "I couldn't validate that tool request, so I stopped safely."

        # Fail closed: an audit write must succeed before a tool is run.
        try:
            self._audit.record(
                event="tool_execution",
                tool_name=tool.name,
                risk_level=tool.risk_level.name.lower(),
                outcome="started",
            )
        except OSError:
            return "I can't safely run the tool because the local audit log is unavailable."

        try:
            result = tool.run(arguments)
            if not isinstance(result, str):
                raise TypeError("Tool result must be text.")
        except Exception as exc:
            try:
                self._audit.record(
                    event="tool_execution",
                    tool_name=tool.name,
                    risk_level=tool.risk_level.name.lower(),
                    outcome="failed",
                    detail=type(exc).__name__,
                )
            except OSError:
                pass
            return "I couldn't complete that safely. The failure was recorded locally if logging was available."

        try:
            self._audit.record(
                event="tool_execution",
                tool_name=tool.name,
                risk_level=tool.risk_level.name.lower(),
                outcome="succeeded",
            )
        except OSError:
            return "The tool ran, but its completion could not be written to the audit log. Please verify the result."
        return result
