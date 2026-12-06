"""Translate supported user phrasing into a small, explicit intent set."""

from dataclasses import dataclass
from enum import StrEnum
from pathlib import PureWindowsPath
import re


class IntentName(StrEnum):
    HELP = "help"
    LOCAL_TIME = "time"
    LIST_FILES = "list_files"
    SEARCH_FILES = "search_files"
    SEARCH_COMPUTER_FILES = "search_computer_files"
    READ_FILE = "read_file"
    CREATE_FILE = "create_file"
    MOVE_FILE = "move_file"
    DELETE_FILE = "delete_file"
    LIST_PERSONAL_FILES = "list_personal_files"
    READ_PERSONAL_FILE = "read_personal_file"
    CREATE_PERSONAL_FILE = "create_personal_file"
    COPY_PERSONAL_FILE = "copy_personal_file"
    MOVE_PERSONAL_FILE = "move_personal_file"
    DELETE_PERSONAL_FILE = "delete_personal_file"
    PLAY_MUSIC = "play_music"
    UPDATE_PROJECT_FILE = "update_project_file"
    LAUNCH_APP = "launch_app"
    OPEN_WEBSITE = "open_website"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Intent:
    name: IntentName
    arguments: dict[str, object]


class IntentParser:
    """Recognize supported phrases without treating text as executable code."""

    _HELP_PHRASES = frozenset({"help", "what can you do", "what can you do?"})
    _TIME_PHRASES = frozenset({"time", "what time is it", "what time is it?"})

    def parse(self, request: str) -> Intent:
        normalized = " ".join(request.casefold().split())
        if normalized in self._HELP_PHRASES:
            return Intent(IntentName.HELP, {})
        if normalized in self._TIME_PHRASES:
            return Intent(IntentName.LOCAL_TIME, {})

        match = re.fullmatch(r"list files(?: in (.+))?", request.strip(), flags=re.IGNORECASE)
        if match:
            path = self._unquote(match.group(1) or ".")
            if self._personal_path(path):
                return Intent(IntentName.LIST_PERSONAL_FILES, {"path": path})
            return Intent(IntentName.LIST_FILES, {"path": path})

        match = re.fullmatch(
            r"(?:find|search) (?:a )?files? (?:for |named |called )?(.+)",
            request.strip(),
            re.I,
        )
        if match:
            return Intent(
                IntentName.SEARCH_COMPUTER_FILES,
                {"query": self._unquote(match.group(1)), "scope": "personal"},
            )

        match = re.fullmatch(
            r"search (?:the )?(?:whole computer|entire computer|all drives) for (?:a )?file (?:named )?(.+)",
            request.strip(),
            re.I,
        )
        if match:
            return Intent(
                IntentName.SEARCH_COMPUTER_FILES,
                {"query": self._unquote(match.group(1)), "scope": "computer"},
            )

        match = re.fullmatch(r"(?:read|show|display) file (.+)", request.strip(), re.I)
        if match:
            path = self._unquote(match.group(1))
            selected = IntentName.READ_PERSONAL_FILE if self._personal_path(path) else IntentName.READ_FILE
            return Intent(selected, {"path": path})

        match = re.fullmatch(r"copy file (.+?) to (.+)", request.strip(), re.I)
        if match:
            source, destination = (self._unquote(match.group(1)), self._unquote(match.group(2)))
            if self._personal_path(source) and self._personal_path(destination):
                return Intent(IntentName.COPY_PERSONAL_FILE, {"source": source, "destination": destination})

        match = re.fullmatch(r"create file (.+?) with content (.*)", request.strip(), re.I | re.S)
        if match:
            path = self._unquote(match.group(1))
            if self._personal_path(path):
                return Intent(IntentName.CREATE_PERSONAL_FILE, {"path": path, "content": self._unquote(match.group(2))})
            return Intent(
                IntentName.CREATE_FILE,
                {
                    "path": self._unquote(match.group(1)),
                    "content": self._unquote(match.group(2)),
                },
            )

        match = re.fullmatch(r"(?:move|rename) file (.+?) to (.+)", request.strip(), re.I)
        if match:
            source, destination = (self._unquote(match.group(1)), self._unquote(match.group(2)))
            if self._personal_path(source) and self._personal_path(destination):
                return Intent(IntentName.MOVE_PERSONAL_FILE, {"source": source, "destination": destination})
            return Intent(
                IntentName.MOVE_FILE,
                {
                    "source": self._unquote(match.group(1)),
                    "destination": self._unquote(match.group(2)),
                },
            )

        match = re.fullmatch(r"(?:delete|remove) file (.+)", request.strip(), re.I)
        if match:
            path = self._unquote(match.group(1))
            selected = IntentName.DELETE_PERSONAL_FILE if self._personal_path(path) else IntentName.DELETE_FILE
            return Intent(selected, {"path": path})

        match = re.fullmatch(r"play (?:music|song|track) (.+?)(?: on spotify)?", request.strip(), re.I)
        if match:
            return Intent(IntentName.PLAY_MUSIC, {"query": self._unquote(match.group(1))})

        match = re.fullmatch(r"open app (.+)", request.strip(), re.I)
        if match:
            return Intent(IntentName.LAUNCH_APP, {"app_name": self._unquote(match.group(1)), "query": ""})

        match = re.fullmatch(r"open website (https://\S+)", request.strip(), re.I)
        if match:
            return Intent(IntentName.OPEN_WEBSITE, {"url": match.group(1)})

        return Intent(IntentName.UNKNOWN, {})

    @staticmethod
    def _unquote(value: str) -> str:
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            return value[1:-1]
        return value

    @staticmethod
    def _personal_path(value: str) -> bool:
        path = PureWindowsPath(value)
        if path.is_absolute():
            return True
        return bool(path.parts and path.parts[0].casefold() in {
            "downloads", "documents", "desktop", "pictures", "music", "videos", "onedrive",
        })
