"""Lazy, local speech-to-text using faster-whisper."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .language import ConversationLanguage


class TranscriptionError(RuntimeError):
    """Raised when local speech recognition is unavailable or fails."""


@dataclass(frozen=True)
class Transcription:
    text: str
    language: ConversationLanguage


class FasterWhisperTranscriber:
    """Load the selected multilingual model only when the first clip arrives."""

    def __init__(self, model_name: str = "base") -> None:
        self._model_name = model_name
        self._model = None

    def transcribe(self, audio: Any) -> Transcription:
        if audio is None or len(audio) == 0:
            return Transcription("", ConversationLanguage.ENGLISH)
        if self._model is None:
            try:
                from faster_whisper import WhisperModel
            except ImportError as exc:
                raise TranscriptionError(
                    'Voice packages are missing. Install them with: '
                    '.\\.venv\\Scripts\\python.exe -m pip install -e ".[voice]"'
                ) from exc
            try:
                self._model = WhisperModel(
                    self._model_name,
                    device="cpu",
                    compute_type="int8",
                    cpu_threads=4,
                )
            except Exception as exc:
                raise TranscriptionError(
                    "The speech model could not be loaded. Check the model download and local disk space."
                ) from exc

        try:
            segments, info = self._model.transcribe(
                audio,
                language=None,
                task="transcribe",
                beam_size=3,
                vad_filter=True,
            )
            text = " ".join(segment.text.strip() for segment in segments).strip()
            language = ConversationLanguage.from_code(info.language)
            if text and language == ConversationLanguage.ENGLISH:
                language = ConversationLanguage.from_text(text)
            return Transcription(text, language)
        except Exception as exc:
            raise TranscriptionError("Speech transcription failed for this recording.") from exc
