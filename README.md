# JARVIS

JARVIS is a Windows personal AI assistant project. We are building it in small, verifiable stages, with a permission layer kept separate from the assistant's planning logic.

## Current stage

Stage 1 is a lightweight command-line shell. It supports a small set of explicitly registered tools and does not connect to an AI provider or execute arbitrary commands. Requests are parsed into a fixed intent set; unknown text is never treated as code or a tool name.

## Requirements

- Python 3.11 or newer
- Windows 11 is the target platform; the starter CLI is standard-library Python

## Run

From this folder, run:

```powershell
python main.py
```

Enter `help` to see the available commands, `time` to ask JARVIS for the local time, or `exit` to close the session.

Each registered tool has a risk level and allowed argument set. The permission policy denies controlled and sensitive actions unless an approval mechanism is implemented. Tool attempts are written to `logs/audit.jsonl` in UTC. The audit log records tool names and outcomes, but not prompts or tool arguments. The `logs/` directory is excluded from Git.

## Project layout

```text
JARVIS/
├── core/              # Request handling and assistant behavior
├── config/            # Local application paths and defaults
├── security/          # Permission decisions, separate from the brain
├── tools/             # Explicitly registered capabilities
├── logs/               # Local audit events (created at runtime; ignored by Git)
├── main.py            # Command-line entry point
├── pyproject.toml      # Project metadata and optional lint settings
└── README.md
```

## Safety boundary

Only tools registered in `tools/registry.py` can be called. `core/intent.py` maps known phrases to tool names; user text cannot choose an arbitrary tool. Each tool declares an argument allowlist and risk level, and `security/permissions.py` makes the allow/deny decision. Audit logging is required before an allowed tool runs, so a logging failure prevents execution. The model layer has not been added yet; future model output must go through these same checks rather than receiving direct shell access.
