"""Explicitly download the bilingual local Piper voice models."""

from __future__ import annotations

import sys

from config.settings import Settings

VOICE_MODELS = ("en_US-joe-medium", "hi_IN-pratham-medium")


def main() -> int:
    try:
        from piper.download_voices import download_voice
    except ImportError:
        print(
            'Install the voice extras first: .\\.venv\\Scripts\\python.exe '
            '-m pip install -e ".[voice]"'
        )
        return 1

    model_dir = Settings.default().voice_models_dir
    model_dir.mkdir(parents=True, exist_ok=True)
    try:
        for voice_name in VOICE_MODELS:
            model_path = model_dir / f"{voice_name}.onnx"
            config_path = model_dir / f"{voice_name}.onnx.json"
            if model_path.is_file() and model_path.stat().st_size > 0 and config_path.is_file():
                print(f"Already installed: {voice_name}")
                continue
            print(f"Downloading {voice_name} to {model_dir} ...")
            download_voice(voice_name, model_dir)
            if not model_path.is_file() or not config_path.is_file():
                raise RuntimeError(
                    f"Download did not produce the expected model files for {voice_name}."
                )
            print(f"Installed: {voice_name}")
    except Exception as exc:
        print(f"Voice model setup failed: {exc}")
        return 1
    print("English and Hindi voice models are ready.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
