# Setup

## Requirements

- Windows 11
- Python 3.11 or newer
- [Ollama for Windows](https://ollama.com/download/windows) for the default local model
- Tkinter (included with the python.org Windows installer)

## Install

Run these commands from the JARVIS project folder in PowerShell. The first command creates the virtual environment; use its interpreter for all Python and pip commands afterward:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e .
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

The default provider is local Ollama. Download the starter model and start JARVIS:

```powershell
ollama pull qwen3.5:2b
.\.venv\Scripts\python.exe main.py
```

JARVIS opens its desktop companion. Add `--terminal` to run the command-line interface:

```powershell
.\.venv\Scripts\python.exe main.py --terminal
```

Ollama runs locally at `127.0.0.1:11434` by default. The `qwen3.5:2b` download is several gigabytes; speed depends on available memory and GPU. Set `JARVIS_OLLAMA_MODEL` in `.env` to use another model already installed in Ollama.

## Optional Python extras

Install the feature groups you need into the same virtual environment. For example:

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[voice,wake,web]"
```

| Extra | Enables |
| --- | --- |
| `ai` | OpenAI and Anthropic SDKs; also used by Gemini and llama.cpp compatible providers |
| `voice` | Microphone input with WebRTC VAD, local Faster-Whisper transcription, and Piper speech output |
| `wake` | OpenWakeWord listener and ONNX runtime |
| `web` | DDGS text search, currently configured for Google's text results; queries are sent to the search service |
| `pdf` | PDF text inspection and PDF operations |
| `documents` | Word `.docx` support and PDF editing dependencies |
| `system` | Windows volume and brightness controls, plus CPU, memory, and battery status |
| `desktop` | Pillow, MSS, pyautogui/pywinauto, pyperclip, pystray, and keyboard hotkey support |

Install every optional feature group with one command:

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[ai,voice,wake,web,pdf,documents,system,desktop]"
```

`pdf` and `documents` overlap on PDF dependencies; installing both is safe. For basic local chat, the base install is enough. Select the corresponding extras before using optional features.

Install the `desktop` extra to use the system tray, optional Ctrl+Space microphone trigger, clipboard context, and approved active-window controls. The hotkey is off until enabled in the desktop UI. `system` provides the existing `pycaw` and `psutil` controls; arbitrary PowerShell scripts are never accepted.

## Configuration

Copy `.env.example` to `.env` if the install steps above did not create it. The template includes the supported variables:

- `JARVIS_BACKEND`: `ollama` (default), `openai`, `anthropic`, `gemini`, `llamacpp`, or `hybrid`
- `JARVIS_OLLAMA_MODEL` and `JARVIS_OLLAMA_URL`: local Ollama model and loopback endpoint
- Provider API keys and model names for optional cloud backends
- `JARVIS_CLOUD_BACKEND`: `openai` (default), `anthropic`, or `gemini` when `JARVIS_BACKEND=hybrid`
- `JARVIS_OWNER_NAME`: desktop greeting name
- `HOME_ASSISTANT_URL` and `HOME_ASSISTANT_TOKEN`: optional Home Assistant REST API origin and long-lived access token
- `JARVIS_WAKE_WORD_MODEL`: optional local custom wake-word model
- `JARVIS_DEVELOPER_MODE=1`: explicitly enable developer-only patch proposals (off unless set)
- `JARVIS_AUDIT_DEBUG=1`: explicitly log full tool arguments; may include private content

Restart JARVIS after changing `.env`. Review the provider's data policy before using cloud backends.

### Hybrid local/cloud routing

Hybrid mode is opt-in. Set `JARVIS_BACKEND=hybrid` and configure the desired cloud provider and API key. Quick and private requests remain on local Ollama; only clear coding, debugging, and web-research requests are eligible for cloud routing, and only while online. Actions and requests involving accounts, personal files, Windows controls, or clipboard remain local. The cloud backend can request only public web search and, when developer mode is enabled, tested patch proposals. A failed cloud request falls back to local Ollama. If cloud credentials or SDKs are missing, hybrid mode stays local and reports the reason.

The connectivity monitor makes a small HTTPS request to `www.google.com/generate_204` every 10 seconds. It sends no JARVIS prompts or personal data; it is used only to decide whether cloud routing is available. Piper speech output remains local in both online and offline states. Approved screen sharing names the configured destination before a screenshot is captured; screen analysis uses local Ollama when the cloud API is unavailable.

## Run and startup options

From the project directory:

```powershell
.\.venv\Scripts\python.exe main.py --install-startup
.\.venv\Scripts\python.exe main.py --remove-startup
.\.venv\Scripts\python.exe main.py --verify-audit
```

File paths for workspace operations are relative to the `workspace/` directory, which JARVIS creates when needed.

## Tests

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

See [Troubleshooting](troubleshooting.md) if setup, providers, or optional hardware are unavailable.
