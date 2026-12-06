"""Local-first task routing with cloud acceleration and offline fallback."""

from __future__ import annotations

import re
from collections.abc import Mapping
from enum import StrEnum

from core.connectivity import ConnectivityMonitor
from core.conversation import ConversationBackend, ConversationError, ToolExecutor
from core.intent import IntentName, IntentParser
from tools.registry import ToolRegistry
from voice.language import ConversationLanguage


class TaskRoute(StrEnum):
    LOCAL = "local"
    CLOUD = "cloud"


class TaskRouter:
    """Keep local actions/private questions local; route explicitly heavy text to cloud."""

    _PRIVATE_PATTERNS = tuple(
        re.compile(pattern, re.I)
        for pattern in (
            r"\b(?:gmail|email|inbox|slack|home assistant)\b",
            r"\b(?:clipboard|copied|personal files?|my files|my folders)\b",
            r"\b(?:volume|mute|brightness|windows settings|system status|battery)\b",
        )
    )
    _CLOUD_PATTERNS = tuple(
        re.compile(pattern, re.I)
        for pattern in (
            r"\b(?:deep|thorough|complex|advanced)\s+(?:research|analysis|coding|code)\b",
            r"\b(?:code|coding|programming|python|javascript|typescript|source code|repository|repo|refactor|debug)\b",
            r"\b(?:search the web|web search|search online|look up online)\b",
            r"\b(?:search|look up|research|find)\b.{0,60}\b(?:web|internet|online|latest|current|news)\b",
            r"\b(?:latest|current|today's|breaking)\b.{0,60}\b(?:news|weather|price|version|events)\b",
        )
    )

    def __init__(self) -> None:
        self._intent_parser = IntentParser()

    def route(self, request: str) -> TaskRoute:
        if self._intent_parser.parse(request).name != IntentName.UNKNOWN:
            return TaskRoute.LOCAL
        if any(pattern.search(request) for pattern in self._PRIVATE_PATTERNS):
            return TaskRoute.LOCAL
        if any(pattern.search(request) for pattern in self._CLOUD_PATTERNS):
            return TaskRoute.CLOUD
        return TaskRoute.LOCAL


class HybridConversation:
    """Route eligible requests to cloud while keeping local tools and fallbacks bounded."""

    CLOUD_TOOL_NAMES = frozenset({"search_web", "update_project_file"})

    def __init__(
        self,
        *,
        local: ConversationBackend | None,
        cloud: ConversationBackend | None,
        connectivity: ConnectivityMonitor,
        cloud_registry: ToolRegistry,
        cloud_name: str,
        router: TaskRouter | None = None,
    ) -> None:
        self._local = local
        self._cloud = cloud
        self.connectivity = connectivity
        self._cloud_registry = cloud_registry
        self._cloud_name = cloud_name
        self._router = router or TaskRouter()
        if self._cloud is not None:
            self.connectivity.start()

    def respond(
        self,
        message: str,
        *,
        language: ConversationLanguage,
        execute_tool: ToolExecutor,
        context: str | None = None,
    ) -> str:
        if not self._should_use_cloud(message):
            return self._respond_local(message, language, execute_tool, context)

        assert self._cloud is not None
        try:
            return self._cloud.respond(
                message,
                language=language,
                execute_tool=self._cloud_tool_executor(execute_tool),
                context=context,
            )
        except ConversationError as cloud_error:
            self.connectivity.check_now()
            try:
                return self._respond_local(message, language, execute_tool, context)
            except ConversationError as local_error:
                raise ConversationError(
                    "The cloud request failed and the local fallback is unavailable. "
                    f"Cloud: {cloud_error} Local: {local_error}"
                ) from local_error

    def respond_with_image(
        self,
        prompt: str,
        image: bytes,
        language: ConversationLanguage,
    ) -> str:
        cloud_image = (
            getattr(self._cloud, "respond_with_image", None)
            if self._cloud is not None
            else None
        )
        if self.connectivity.online is True and callable(cloud_image):
            try:
                return cloud_image(prompt, image, language)
            except ConversationError as cloud_error:
                self.connectivity.check_now()
                try:
                    return self._respond_local_image(prompt, image, language)
                except ConversationError as local_error:
                    raise ConversationError(
                        "Cloud screen analysis failed and local vision is unavailable. "
                        f"Cloud: {cloud_error} Local: {local_error}"
                    ) from local_error
        return self._respond_local_image(prompt, image, language)

    def image_destination(self) -> str:
        cloud_image = (
            getattr(self._cloud, "respond_with_image", None)
            if self._cloud is not None
            else None
        )
        if callable(cloud_image):
            if self.connectivity.online is True:
                return f"the configured {self._cloud_name} cloud API"
            if self.connectivity.online is False:
                return (
                    f"local Ollama right now; this may use the configured "
                    f"{self._cloud_name} cloud API if connectivity returns before analysis"
                )
            return f"the configured {self._cloud_name} cloud API when online, otherwise local Ollama"
        return "local Ollama"

    @property
    def connectivity_status(self) -> str:
        if self._cloud is None:
            return "Hybrid mode is local-only because the configured cloud provider is unavailable."
        if self.connectivity.online is True:
            return (
                f"Internet is online; explicit coding and web research may use "
                f"{self._cloud_name}. Private and quick tasks stay local."
            )
        if self.connectivity.online is False:
            return "Internet is offline; requests stay local and cloud tasks use Ollama fallback."
        return "Checking internet connectivity; requests stay local until the check completes."

    def close(self) -> None:
        if self._cloud is not None:
            self.connectivity.stop()

    def _should_use_cloud(self, message: str) -> bool:
        return (
            self._cloud is not None
            and self.connectivity.online is True
            and self._router.route(message) == TaskRoute.CLOUD
        )

    def _respond_local(
        self,
        message: str,
        language: ConversationLanguage,
        execute_tool: ToolExecutor,
        context: str | None,
    ) -> str:
        if self._local is None:
            raise ConversationError("The local Ollama fallback is not configured.")
        if context is None:
            return self._local.respond(
                message,
                language=language,
                execute_tool=execute_tool,
            )
        return self._local.respond(
            message,
            language=language,
            execute_tool=execute_tool,
            context=context,
        )

    def _respond_local_image(
        self,
        prompt: str,
        image: bytes,
        language: ConversationLanguage,
    ) -> str:
        method = getattr(self._local, "respond_with_image", None)
        if not callable(method):
            raise ConversationError("Local Ollama vision is unavailable.")
        return method(prompt, image, language)

    def _cloud_tool_executor(self, executor: ToolExecutor) -> ToolExecutor:
        def execute(name: str, arguments: Mapping[str, object]) -> str:
            if name not in self.CLOUD_TOOL_NAMES or name not in self._cloud_registry.all():
                return (
                    "Not run. Hybrid cloud requests may use only public web search and "
                    "the developer-only tested patch tool."
                )
            return executor(name, arguments)

        return execute
