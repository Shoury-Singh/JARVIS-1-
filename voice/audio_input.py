"""Explicit, short, one-shot microphone capture."""

from __future__ import annotations

import math
from collections import deque
from typing import Any


class AudioInputError(RuntimeError):
    """Raised when an audio clip cannot be captured from the microphone."""


class MicrophoneRecorder:
    """Record only after an explicit caller request; never keeps a hot mic open."""

    SAMPLE_RATE = 16_000
    MAX_SECONDS = 15
    VAD_FRAME_MILLISECONDS = 30
    PRE_ROLL_FRAMES = 6
    TRAILING_AUDIO_FRAMES = 5

    def record(self, duration_seconds: int = 8) -> Any:
        if not 1 <= duration_seconds <= self.MAX_SECONDS:
            raise ValueError(f"Recording duration must be between 1 and {self.MAX_SECONDS} seconds.")
        try:
            import sounddevice as sd
        except ImportError as exc:
            raise AudioInputError(
                'Voice packages are missing. Install them with: '
                '.\\.venv\\Scripts\\python.exe -m pip install -e ".[voice]"'
            ) from exc

        try:
            device = sd.query_devices(kind="input")
            if device["max_input_channels"] < 1:
                raise AudioInputError("No microphone input is available.")
            audio = sd.rec(
                int(duration_seconds * self.SAMPLE_RATE),
                samplerate=self.SAMPLE_RATE,
                channels=1,
                dtype="float32",
                device=None,
            )
            sd.wait()
            return audio.reshape(-1)
        except AudioInputError:
            raise
        except Exception as exc:
            raise AudioInputError(
                "Microphone capture failed. Check Windows microphone access and device settings."
            ) from exc

    def record_until_silence(
        self,
        *,
        max_duration_seconds: int = 8,
        start_timeout_seconds: float = 4.0,
        silence_duration_seconds: float = 0.8,
    ) -> Any:
        """Record one utterance and stop after local WebRTC VAD detects trailing silence."""
        if not 1 <= max_duration_seconds <= self.MAX_SECONDS:
            raise ValueError(
                f"Maximum recording duration must be between 1 and {self.MAX_SECONDS} seconds."
            )
        if (
            not math.isfinite(start_timeout_seconds)
            or not 0.1 <= start_timeout_seconds <= max_duration_seconds
        ):
            raise ValueError(
                "Speech start timeout must be between 0.1 seconds and the recording limit."
            )
        if not math.isfinite(silence_duration_seconds) or not 0.06 <= silence_duration_seconds <= 2:
            raise ValueError("Trailing silence must be between 0.06 and 2 seconds.")

        try:
            import numpy as np
            import sounddevice as sd
            import webrtcvad
        except ImportError as exc:
            raise AudioInputError(
                'Voice and VAD packages are missing. Install them with: '
                '.\\.venv\\Scripts\\python.exe -m pip install -e ".[voice]"'
            ) from exc

        frame_samples = self.SAMPLE_RATE * self.VAD_FRAME_MILLISECONDS // 1_000
        max_frames = max_duration_seconds * self.SAMPLE_RATE // frame_samples
        start_timeout_frames = math.ceil(
            start_timeout_seconds * self.SAMPLE_RATE / frame_samples
        )
        silence_frames = max(
            1,
            math.ceil(silence_duration_seconds * self.SAMPLE_RATE / frame_samples),
        )
        pre_roll: deque[Any] = deque(maxlen=self.PRE_ROLL_FRAMES)
        audio_frames: list[Any] = []
        speech_started = False
        silence_count = 0

        try:
            vad = webrtcvad.Vad(2)
            device = sd.query_devices(kind="input")
            if device["max_input_channels"] < 1:
                raise AudioInputError("No microphone input is available.")
            with sd.InputStream(
                samplerate=self.SAMPLE_RATE,
                channels=1,
                dtype="int16",
                blocksize=frame_samples,
            ) as stream:
                for frame_index in range(max_frames):
                    frame, overflowed = stream.read(frame_samples)
                    if overflowed:
                        continue
                    pcm_frame = np.asarray(frame, dtype=np.int16).reshape(-1)
                    if pcm_frame.size != frame_samples:
                        raise AudioInputError("The microphone returned an invalid VAD frame.")
                    is_speech = vad.is_speech(pcm_frame.tobytes(), self.SAMPLE_RATE)

                    if not speech_started:
                        if is_speech:
                            audio_frames.extend(pre_roll)
                            audio_frames.append(pcm_frame.copy())
                            speech_started = True
                        else:
                            pre_roll.append(pcm_frame.copy())
                            if frame_index + 1 >= start_timeout_frames:
                                break
                        continue

                    audio_frames.append(pcm_frame.copy())
                    silence_count = 0 if is_speech else silence_count + 1
                    if silence_count >= silence_frames:
                        break
        except AudioInputError:
            raise
        except Exception as exc:
            raise AudioInputError(
                "VAD microphone capture failed. Check Windows microphone access and device settings."
            ) from exc

        if not speech_started:
            return np.empty(0, dtype=np.float32)
        frames_to_trim = max(0, silence_count - self.TRAILING_AUDIO_FRAMES)
        if frames_to_trim:
            del audio_frames[-frames_to_trim:]
        audio = np.concatenate(audio_frames).astype(np.float32)
        return audio / 32_768
