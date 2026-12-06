"""Tests for local voice activity detection and utterance endpointing."""

import struct
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from voice.audio_input import AudioInputError, MicrophoneRecorder


class FakeArray:
    def __init__(self, values) -> None:
        self.values = list(values)

    @property
    def size(self) -> int:
        return len(self.values)

    def reshape(self, *_shape):
        return self

    def tobytes(self) -> bytes:
        return struct.pack("<" + "h" * self.size, *self.values)

    def copy(self):
        return FakeArray(self.values)

    def astype(self, _dtype):
        return self

    def __truediv__(self, divisor):
        return FakeArray(value / divisor for value in self.values)


class FakeStream:
    def __init__(self, frames) -> None:
        self.frames = iter(frames)
        self.read_count = 0

    def __enter__(self):
        return self

    def __exit__(self, *_args) -> None:
        return None

    def read(self, _frame_samples: int):
        self.read_count += 1
        return next(self.frames), False


class FakeVAD:
    def is_speech(self, frame: bytes, sample_rate: int) -> bool:
        samples = struct.unpack("<" + "h" * (len(frame) // 2), frame)
        return sample_rate == MicrophoneRecorder.SAMPLE_RATE and any(samples)


class AudioInputTests(unittest.TestCase):
    def _fake_modules(self, frames):
        stream = FakeStream(frames)
        numpy = SimpleNamespace(
            int16="int16",
            float32="float32",
            asarray=lambda frame, **_kwargs: FakeArray(frame.values),
            empty=lambda size, **_kwargs: FakeArray([0] * size),
            concatenate=lambda arrays: FakeArray(
                value for array in arrays for value in array.values
            ),
        )
        sounddevice = SimpleNamespace(
            query_devices=lambda **_kwargs: {"max_input_channels": 1},
            InputStream=lambda **_kwargs: stream,
        )
        webrtcvad = SimpleNamespace(Vad=lambda _mode: FakeVAD())
        return stream, {
            "numpy": numpy,
            "sounddevice": sounddevice,
            "webrtcvad": webrtcvad,
        }

    def test_records_until_trailing_silence_and_includes_preroll(self) -> None:
        silent = FakeArray([0] * 480)
        speech = FakeArray([2_000] * 480)
        stream, modules = self._fake_modules(
            [silent, silent, speech, speech, silent, silent, silent, speech]
        )
        with patch.dict(sys.modules, modules):
            audio = MicrophoneRecorder().record_until_silence(
                max_duration_seconds=2,
                start_timeout_seconds=1,
                silence_duration_seconds=0.09,
            )

        self.assertEqual(stream.read_count, 7)
        self.assertEqual(audio.size, 7 * 480)
        self.assertGreater(max(audio.values), 0)

    def test_returns_empty_audio_when_no_speech_starts(self) -> None:
        silent = FakeArray([0] * 480)
        stream, modules = self._fake_modules([silent] * 5)
        with patch.dict(sys.modules, modules):
            audio = MicrophoneRecorder().record_until_silence(
                max_duration_seconds=2,
                start_timeout_seconds=0.1,
                silence_duration_seconds=0.3,
            )

        self.assertEqual(stream.read_count, 4)
        self.assertEqual(audio.size, 0)

    def test_rejects_unbounded_vad_settings(self) -> None:
        recorder = MicrophoneRecorder()
        with self.assertRaises(ValueError):
            recorder.record_until_silence(max_duration_seconds=60)
        with self.assertRaises(ValueError):
            recorder.record_until_silence(silence_duration_seconds=5)

    def test_missing_vad_dependency_is_reported(self) -> None:
        with (
            patch.dict(sys.modules, {"sounddevice": None, "webrtcvad": None}),
            self.assertRaisesRegex(AudioInputError, "Voice and VAD packages are missing"),
        ):
            MicrophoneRecorder().record_until_silence()


if __name__ == "__main__":
    unittest.main()
