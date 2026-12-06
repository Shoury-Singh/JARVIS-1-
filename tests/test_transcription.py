"""Tests for local Faster-Whisper configuration and VAD usage."""

import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from voice.language import ConversationLanguage
from voice.transcription import FasterWhisperTranscriber


class TranscriptionTests(unittest.TestCase):
    def test_uses_local_int8_model_and_vad_filter(self) -> None:
        calls = {}

        class FakeModel:
            def transcribe(self, audio, **kwargs):
                calls["audio"] = audio
                calls["options"] = kwargs
                return [SimpleNamespace(text="Hello there.")], SimpleNamespace(language="en")

        def create_model(model_name, **kwargs):
            calls["model"] = model_name
            calls["model_options"] = kwargs
            return FakeModel()

        with patch.dict(
            sys.modules,
            {"faster_whisper": SimpleNamespace(WhisperModel=create_model)},
        ):
            result = FasterWhisperTranscriber().transcribe([0.0, 0.1])

        self.assertEqual(result.text, "Hello there.")
        self.assertEqual(result.language, ConversationLanguage.ENGLISH)
        self.assertEqual(calls["model_options"]["device"], "cpu")
        self.assertEqual(calls["model_options"]["compute_type"], "int8")
        self.assertTrue(calls["options"]["vad_filter"])


if __name__ == "__main__":
    unittest.main()
