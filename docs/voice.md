# Voice

Install voice packages into the project virtual environment:

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[voice]"
```

The optional voice features provide microphone capture with local WebRTC VAD, local faster-whisper transcription, and local Piper speech output. Push-to-talk and hands-free turns start on detected speech and end after a short silence, with an eight-second maximum. Faster-Whisper also applies its local VAD filter. JARVIS supports English and Hindi voice selection; the configured Piper voices are `en_US-joe-medium` and `hi_IN-pratham-medium`. Transcription and speech synthesis run locally. Speech recognition model files download on first use.

## Download voices

After installing the extras, download the configured Piper voice models using the venv interpreter:

```powershell
.\.venv\Scripts\python.exe -m voice.download_models
```

Voice models are stored under the ignored `models/voices/` directory and are not uploaded by JARVIS. Review model licenses before redistribution. Piper's engine is GPL-3.0-or-later; review that license before packaging or publishing JARVIS.

## Use voice

- In the desktop companion, click **Mic**, speak, then pause for a short push-to-talk turn.
- Enable **Hands-free wake listening**, say **“Hey Jarvis”**, pause, then speak.
- In terminal mode, type `voice` or `handsfree` to enter voice interaction.
- Ctrl+C stops terminal hands-free listening.

The built-in OpenWakeWord model recognizes “Hey Jarvis,” not “Hello Jarvis.” Wake-word detection runs locally on short microphone frames and does not call an API. Set `JARVIS_WAKE_WORD_MODEL` to a local custom model file to use another phrase. Wake detection is not voice identity verification. Game audio may reduce detection reliability.

Audio is transcribed locally before the request text is sent to the configured conversation backend. Cloud backends receive the transcript; local Ollama stays on this computer.

See [Setup](setup.md#optional-python-extras) for the full extras list and [Troubleshooting](troubleshooting.md) for microphone and model issues.
