"""Optional continuous local wake-word detection for hands-free voice turns."""

from __future__ import annotations

import os
import threading
from pathlib import Path

from config.settings import Settings


class WakeWordError(RuntimeError):
    """Raised when wake-word listening cannot be started."""


class WakeWordListener:
    """Wait for OpenWakeWord, then hand one request to the normal voice session."""

    SAMPLE_RATE = 16_000
    FRAME_SAMPLES = 1_280  # OpenWakeWord expects 80 ms frames at 16 kHz.

    def __init__(self, threshold: float = 0.55) -> None:
        if not 0.1 <= threshold <= 0.99:
            raise ValueError("Wake threshold must be between 0.1 and 0.99.")
        self.threshold = threshold

    def wait_for_activation(self, stop_event: threading.Event | None = None) -> str | None:
        try:
            import numpy as np
            import sounddevice as sd
            from openwakeword.model import Model
        except ImportError as exc:
            raise WakeWordError(
                'Hands-free voice packages are missing. Run: '
                '.\\.venv\\Scripts\\python.exe -m pip install -e ".[voice,wake]"'
            ) from exc

        custom_model = os.environ.get("JARVIS_WAKE_WORD_MODEL", "").strip()
        if custom_model:
            wake_model = custom_model
        else:
            model_dir = Settings.default().project_dir / "models" / "wake"
            model_path = model_dir / "hey_jarvis_v0.1.onnx"
            if not model_path.is_file():
                try:
                    from openwakeword.utils import download_models

                    download_models(model_names=["hey_jarvis_v0.1"], target_directory=str(model_dir))
                except Exception as exc:
                    raise WakeWordError(
                        "The local Hey Jarvis wake model is missing. Connect to the internet once so JARVIS can download it."
                    ) from exc
            if not model_path.is_file():
                raise WakeWordError("The Hey Jarvis wake model did not download correctly.")
            wake_model = str(model_path)
        try:
            model = Model(
                wakeword_models=[wake_model],
                inference_framework="onnx",
                melspec_model_path=str(model_dir / "melspectrogram.onnx") if not custom_model else "",
                embedding_model_path=str(model_dir / "embedding_model.onnx") if not custom_model else "",
            )
            with sd.InputStream(
                samplerate=self.SAMPLE_RATE,
                channels=1,
                dtype="int16",
                blocksize=self.FRAME_SAMPLES,
            ) as stream:
                while True:
                    if stop_event is not None and stop_event.is_set():
                        return None
                    frame, overflowed = stream.read(self.FRAME_SAMPLES)
                    if overflowed:
                        continue
                    scores = model.predict(np.asarray(frame).reshape(-1))
                    if max(scores.values(), default=0.0) >= self.threshold:
                        model.reset()
                        return wake_model
        except KeyboardInterrupt:
            raise
        except Exception as exc:
            raise WakeWordError(
                "Wake-word listening failed. Check microphone access and JARVIS_WAKE_WORD_MODEL."
            ) from exc
