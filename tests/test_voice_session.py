"""Voice interaction tests that do not require microphone hardware or models."""

import unittest

from voice.audio_input import MicrophoneRecorder
from voice.language import ConversationLanguage
from voice.session import VoiceSession, speech_friendly_response
from voice.speech_output import PiperSpeaker, SpeechOutputError
from voice.transcription import Transcription


class FakeRecorder:
    def record(self, duration_seconds: int = 8):
        return [0.0, 0.1]


class FakeVADRecorder(FakeRecorder):
    def __init__(self) -> None:
        self.max_duration_seconds = 0

    def record_until_silence(self, *, max_duration_seconds: int):
        self.max_duration_seconds = max_duration_seconds
        return [0.0, 0.1]


class FakeTranscriber:
    def __init__(self, text: str, language: ConversationLanguage = ConversationLanguage.ENGLISH) -> None:
        self.transcription = Transcription(text, language)

    def transcribe(self, _audio) -> Transcription:
        return self.transcription


class FakeSpeaker:
    def __init__(self) -> None:
        self.spoken: list[str] = []

    def speak(self, text: str, language: ConversationLanguage) -> None:
        self.spoken.append(f"{language.value}:{text}")


class VoiceSessionTests(unittest.TestCase):
    def test_one_turn_transcribes_responds_and_speaks(self) -> None:
        speaker = FakeSpeaker()
        session = VoiceSession(
            lambda transcript, language: f"Reply ({language.value}) to: {transcript}",
            recorder=FakeRecorder(),
            transcriber=FakeTranscriber("hello JARVIS", ConversationLanguage.ENGLISH),
            speaker=speaker,
        )

        turn = session.run_once()

        self.assertEqual(turn.transcript, "hello JARVIS")
        self.assertEqual(turn.language, ConversationLanguage.ENGLISH)
        self.assertEqual(turn.response, "Reply (en) to: hello JARVIS")
        self.assertEqual(speaker.spoken, ["en:Reply (en) to: hello JARVIS"])

    def test_voice_session_uses_vad_to_end_a_speech_turn(self) -> None:
        recorder = FakeVADRecorder()
        session = VoiceSession(
            lambda transcript, language: f"Reply ({language.value}) to: {transcript}",
            recorder=recorder,
            transcriber=FakeTranscriber("hello JARVIS"),
            speaker=FakeSpeaker(),
        )

        session.run_once(duration_seconds=10)

        self.assertEqual(recorder.max_duration_seconds, 10)

    def test_silence_does_not_call_conversation_handler(self) -> None:
        speaker = FakeSpeaker()
        session = VoiceSession(
            lambda _transcript, _language: self.fail("Empty transcript must not be sent to the conversation handler."),
            recorder=FakeRecorder(),
            transcriber=FakeTranscriber(""),
            speaker=speaker,
        )

        turn = session.run_once()

        self.assertEqual(turn.transcript, "")
        self.assertIn("didn't hear", turn.response)
        self.assertEqual(speaker.spoken, ["en:" + turn.response])

    def test_patch_diff_is_summarized_for_speech_but_kept_in_turn(self) -> None:
        speaker = FakeSpeaker()
        patch_result = (
            "Automated unit tests passed (1 test). Patch saved outside the project: "
            "C:\\proposals\\change.patch\n\n" + ("diff " * 1_000)
        )
        session = VoiceSession(
            lambda _transcript, _language: patch_result,
            recorder=FakeRecorder(),
            transcriber=FakeTranscriber("propose a change"),
            speaker=speaker,
        )

        turn = session.run_once()

        self.assertEqual(turn.response, patch_result)
        self.assertEqual(
            speaker.spoken,
            ["en:The tests passed. I saved the patch for review; the live project was not changed."],
        )
        self.assertEqual(
            speech_friendly_response("normal response", ConversationLanguage.ENGLISH),
            "normal response",
        )

    def test_recorder_rejects_unbounded_recording(self) -> None:
        with self.assertRaises(ValueError):
            MicrophoneRecorder().record(60)

    def test_language_detection_selects_english_or_hindi(self) -> None:
        self.assertEqual(ConversationLanguage.from_code("hi-IN"), ConversationLanguage.HINDI)
        self.assertEqual(ConversationLanguage.from_code("en-US"), ConversationLanguage.ENGLISH)
        self.assertEqual(ConversationLanguage.from_text("नमस्ते JARVIS"), ConversationLanguage.HINDI)
        self.assertEqual(ConversationLanguage.from_text("Hello JARVIS"), ConversationLanguage.ENGLISH)

    def test_speaker_does_not_fall_back_to_wrong_language_voice(self) -> None:
        from pathlib import Path
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as temp_dir:
            speaker = PiperSpeaker(Path(temp_dir))
            with self.assertRaisesRegex(SpeechOutputError, "hindi voice is not installed"):
                speaker.speak("नमस्ते", ConversationLanguage.HINDI)


if __name__ == "__main__":
    unittest.main()
