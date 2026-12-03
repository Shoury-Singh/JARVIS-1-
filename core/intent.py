"""Translate supported user phrasing into a small, explicit intent set."""

from dataclasses import dataclass
from enum import StrEnum


class IntentName(StrEnum):
    HELP = "help"
    LOCAL_TIME = "time"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Intent:
    name: IntentName


class IntentParser:
    """Recognize supported phrases without treating text as executable code."""

    _HELP_PHRASES = frozenset({"help", "what can you do", "what can you do?"})
    _TIME_PHRASES = frozenset({"time", "what time is it", "what time is it?"})

    def parse(self, request: str) -> Intent:
        normalized = " ".join(request.casefold().split())
        if normalized in self._HELP_PHRASES:
            return Intent(IntentName.HELP)
        if normalized in self._TIME_PHRASES:
            return Intent(IntentName.LOCAL_TIME)
        return Intent(IntentName.UNKNOWN)
