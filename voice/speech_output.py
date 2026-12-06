"""Offline bilingual neural text-to-speech using Piper voice models."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .language import ConversationLanguage


class SpeechOutputError(RuntimeError):
    """Raised when local speech output is unavailable."""


class PiperSpeaker:
    """Speak English or Hindi with a language-matched local neural voice."""

    VOICE_MODELS = {
        ConversationLanguage.ENGLISH: "en_US-joe-medium",
        ConversationLanguage.HINDI: "hi_IN-pratham-medium",
    }

    def __init__(self, model_dir: Path) -> None:
        self._model_dir = model_dir
        self._voices: dict[ConversationLanguage, Any] = {}

    def speak(self, text: str, language: ConversationLanguage) -> None:
        if not text:
            return
        voice = self._load_voice(language)
        try:
            import sounddevice as sd
        except ImportError as exc:
            raise SpeechOutputError(
                'Voice packages are missing. Install them with: '
                '.\\.venv\\Scripts\\python.exe -m pip install -e ".[voice]"'
            ) from exc

        try:
            for chunk in voice.synthesize(text):
                sd.play(chunk.audio_float_array, samplerate=chunk.sample_rate)
                sd.wait()
        except Exception as exc:
            raise SpeechOutputError("The local speech voice failed to play this reply.") from exc

    def _load_voice(self, language: ConversationLanguage) -> Any:
        if language in self._voices:
            return self._voices[language]

        voice_name = self.VOICE_MODELS[language]
        model_path = self._model_dir / f"{voice_name}.onnx"
        if not model_path.is_file() or not Path(f"{model_path}.json").is_file():
            raise SpeechOutputError(
                f"The {language.name.lower()} voice is not installed. "
                "Run '.\\.venv\\Scripts\\python.exe -m voice.download_models' "
                "once to install both voices."
            )

        try:
            from piper import PiperVoice
        except ImportError as exc:
            raise SpeechOutputError(
                'Voice packages are missing. Install them with: '
                '.\\.venv\\Scripts\\python.exe -m pip install -e ".[voice]"'
            ) from exc
        try:
            voice = PiperVoice.load(model_path)
        except Exception as exc:
            raise SpeechOutputError(f"The local {language.name.lower()} voice model could not be loaded.") from exc
        self._voices[language] = voice
        return voice

    def close(self) -> None:
        """Release cached model references when a voice session ends."""
        self._voices.clear()
