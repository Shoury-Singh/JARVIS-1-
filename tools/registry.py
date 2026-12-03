"""Typed registry of the explicitly available JARVIS capabilities."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from types import MappingProxyType
from typing import Callable, Mapping

from security.permissions import RiskLevel


ToolArguments = Mapping[str, object]
ToolFunction = Callable[[ToolArguments], str]


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    risk_level: RiskLevel
    run: ToolFunction
    allowed_arguments: frozenset[str] = field(default_factory=frozenset)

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


class ToolRegistry:
    """Store and retrieve only explicitly registered tools."""

    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        if not tool.name or tool.name.strip() != tool.name:
            raise ValueError("Tool names must be non-empty and have no surrounding whitespace.")
        if not tool.description.strip():
            raise ValueError(f"Tool '{tool.name}' must have a description.")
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


def build_default_registry() -> ToolRegistry:
    registry = ToolRegistry()
    registry.register(
        Tool(
            name="help",
            description="List the commands available in this starter version.",
            risk_level=RiskLevel.OBSERVE,
            run=lambda _arguments: "Available commands: help, time, exit.",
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
    return registry
