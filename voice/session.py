"""One-turn voice interaction assembled from injectable audio components."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from .audio_input import MicrophoneRecorder
from .language import ConversationLanguage
from .speech_output import PiperSpeaker
from .transcription import FasterWhisperTranscriber, Transcription


class Transcriber(Protocol):
    def transcribe(self, audio: Any) -> Transcription: ...


class Speaker(Protocol):
    def speak(self, text: str, language: ConversationLanguage) -> None: ...


class Recorder(Protocol):
    def record(self, duration_seconds: int = 8) -> Any: ...


@dataclass(frozen=True)
class VoiceTurn:
    transcript: str
    language: ConversationLanguage
    response: str


def speech_friendly_response(
    response: str,
    language: ConversationLanguage,
) -> str:
    """Avoid reading a full code diff aloud after a tested patch proposal."""
    if "Patch saved outside the project:" not in response:
        return response
    if language == ConversationLanguage.HINDI:
        return "परीक्षण पास हुए। समीक्षा के लिए पैच सहेजा है; लाइव प्रोजेक्ट नहीं बदला।"
    return "The tests passed. I saved the patch for review; the live project was not changed."


class VoiceSession:
    """Record one user-requested clip, handle its transcript, then speak once."""

    def __init__(
        self,
        respond: Callable[[str, ConversationLanguage], str],
        *,
        recorder: Recorder | None = None,
        transcriber: Transcriber | None = None,
        speaker: Speaker | None = None,
        voice_models_dir=None,
    ) -> None:
        if voice_models_dir is None:
            from config.settings import Settings

            voice_models_dir = Settings.default().voice_models_dir
        self._respond = respond
        self._recorder = recorder or MicrophoneRecorder()
        self._transcriber = transcriber or FasterWhisperTranscriber()
        self._speaker = speaker or PiperSpeaker(voice_models_dir)

    def run_once(self, duration_seconds: int = 8) -> VoiceTurn:
        vad_record = getattr(self._recorder, "record_until_silence", None)
        if callable(vad_record):
            audio = vad_record(max_duration_seconds=duration_seconds)
        else:
            audio = self._recorder.record(duration_seconds)
        transcription = self._transcriber.transcribe(audio)
        transcript = transcription.text
        if not transcript:
            response = "I didn't hear speech clearly. Please try again."
        else:
            response = self._respond(transcript, transcription.language)
        self._speaker.speak(
            speech_friendly_response(response, transcription.language),
            transcription.language,
        )
        return VoiceTurn(
            transcript=transcript,
            language=transcription.language,
            response=response,
        )

    def close(self) -> None:
        close = getattr(self._speaker, "close", None)
        if callable(close):
            close()
