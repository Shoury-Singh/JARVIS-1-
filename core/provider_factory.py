"""Select the configured conversation backend without changing voice handling."""

from __future__ import annotations

import os

from core.anthropic_conversation import AnthropicConversation
from core.connectivity import ConnectivityMonitor
from core.conversation import ConversationBackend, ConversationError, OpenAIConversation
from core.hybrid_conversation import HybridConversation
from core.ollama_conversation import OllamaConversation
from core.openai_compatible_conversation import OpenAICompatibleConversation
from tools.registry import ToolRegistry

SUPPORTED_BACKENDS = "ollama, openai, anthropic, gemini, llamacpp, or hybrid"
SUPPORTED_HYBRID_CLOUD_BACKENDS = frozenset({"openai", "anthropic", "gemini", "google"})


def create_conversation(
    registry: ToolRegistry,
    *,
    backend: str | None = None,
    keep_unavailable_ollama: bool = False,
) -> tuple[ConversationBackend | None, str]:
    """Create the requested model backend and return its user-facing readiness."""
    selected = (backend or os.environ.get("JARVIS_BACKEND", "ollama")).strip().casefold()
    if selected == "hybrid":
        local, local_status = create_conversation(
            registry,
            backend="ollama",
            keep_unavailable_ollama=True,
        )
        cloud_name = os.environ.get("JARVIS_CLOUD_BACKEND", "openai").strip().casefold()
        cloud_registry = ToolRegistry()
        for name in sorted(HybridConversation.CLOUD_TOOL_NAMES):
            if name in registry.all():
                cloud_registry.register(registry.get(name))

        cloud: ConversationBackend | None = None
        cloud_status: str
        provider_labels = {
            "openai": "OpenAI",
            "anthropic": "Anthropic",
            "gemini": "Google Gemini",
            "google": "Google Gemini",
        }
        if cloud_name not in SUPPORTED_HYBRID_CLOUD_BACKENDS:
            cloud_status = (
                "Cloud routing is unavailable: JARVIS_CLOUD_BACKEND must be "
                "openai, anthropic, or gemini."
            )
        else:
            cloud, cloud_status = create_conversation(
                cloud_registry,
                backend=cloud_name,
            )
        provider_name = provider_labels.get(cloud_name, cloud_name)
        hybrid = HybridConversation(
            local=local,
            cloud=cloud,
            connectivity=ConnectivityMonitor(),
            cloud_registry=cloud_registry,
            cloud_name=provider_name,
        )
        status = (
            "Hybrid routing active: private and quick tasks use local Ollama; coding and web "
            "research use the configured cloud API only while online. Connectivity is checked "
            "every 10 seconds. Speech output remains local Piper. "
            f"Local: {local_status} Cloud: {cloud_status}"
        )
        return hybrid, status

    if selected == "ollama":
        try:
            conversation = OllamaConversation(registry)
            ready, status = conversation.check_available()
            if ready or keep_unavailable_ollama:
                if not ready:
                    status += " JARVIS will retry when you send your first request."
                return conversation, status
            return None, status
        except ConversationError as exc:
            return None, str(exc)

    if selected == "openai":
        try:
            return OpenAIConversation(registry), "OpenAI conversation is connected."
        except ConversationError as exc:
            return None, str(exc)

    if selected == "anthropic":
        try:
            return AnthropicConversation(registry), "Anthropic conversation is connected."
        except ConversationError as exc:
            return None, str(exc)

    if selected in {"gemini", "google"}:
        try:
            conversation = OpenAICompatibleConversation(
                registry,
                provider_name="Gemini",
                model=os.environ.get("JARVIS_GEMINI_MODEL", "gemini-4-hydrogen"),
                base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
                api_key=os.environ.get("GEMINI_API_KEY"),
                api_key_name="GEMINI_API_KEY",
            )
            return conversation, "Google Gemini conversation is connected."
        except ConversationError as exc:
            return None, str(exc)

    if selected.replace(".", "").replace("_", "").replace("-", "") == "llamacpp":
        try:
            conversation = OpenAICompatibleConversation(
                registry,
                provider_name="llama.cpp",
                model=os.environ.get("JARVIS_LLAMACPP_MODEL", "local-model"),
                base_url=os.environ.get("JARVIS_LLAMACPP_URL", "http://127.0.0.1:8080/v1"),
                api_key=os.environ.get("JARVIS_LLAMACPP_API_KEY"),
                api_key_name="JARVIS_LLAMACPP_API_KEY",
                local=True,
            )
            return conversation, "Local llama.cpp chat-completions backend is configured."
        except ConversationError as exc:
            return None, str(exc)

    return None, f"Unknown JARVIS_BACKEND. Choose {SUPPORTED_BACKENDS} in .env."
