# JARVIS

JARVIS is a Windows personal AI assistant with a permission layer around its tools. It uses a local Ollama model by default and does not execute arbitrary shell commands.

## Quick start

Requirements: Windows 11, Python 3.11+, and [Ollama for Windows](https://ollama.com/download/windows).

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e .
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
ollama pull qwen3.5:2b
.\.venv\Scripts\python.exe main.py
```

JARVIS opens its desktop companion. Use `.\.venv\Scripts\python.exe main.py --terminal` for the terminal interface. See [Setup](docs/setup.md) for optional features, configuration, and a complete extras list.

## Features

- English and Hindi text and voice conversations, local speech endpointing, and optional OpenWakeWord listening.
- Screen questions with an explicit one-time share prompt; attach supported files for contextual summaries.
- Bounded workspace and personal-file tools, document inspection/editing, web search, and optional Gmail, Slack, and Spotify connectors.
- Windows settings, CPU/memory/battery status, fixed PowerShell queries, approved active-window controls, clipboard context, and allowlisted Home Assistant controls.
- Optional system-tray minimization and an opt-in Ctrl+Space microphone hotkey, alongside wake-word listening.
- Multi-step workflows can run on intervals while the desktop session is active; controlled and sensitive steps always ask for approval.
- Optional hybrid routing keeps private and quick requests local, with explicit coding/web tasks sent to a configured cloud provider only when online.
- Developer-only source patch proposals, disabled by default.

See the guides for [voice](docs/voice.md), [connectors](docs/connectors.md), and [troubleshooting](docs/troubleshooting.md).

## Safety summary

Only registered tools can run; JARVIS does not execute arbitrary shell commands, PowerShell text, or scripts. Fixed PowerShell queries and UI actions require approval; common destructive controls are blocked from generic UI automation. File deletion, email sending, Home Assistant controls, and other sensitive actions require separate approval. File access is bounded, and audit events record paths without logging full arguments by default. Screen captures, clipboard contents, and attached file contents are shared only after confirmation; document contents are treated as untrusted. Hybrid routing is opt-in; its connectivity checks send no user data, and cloud-bound screen shares disclose their destination first. Self-editing is disabled by default and, when explicitly enabled, creates a tested patch without changing the live project. See the [security model](docs/security-model.md) for details.
