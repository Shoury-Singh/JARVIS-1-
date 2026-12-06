# Security model

JARVIS keeps model planning separate from local permissions. A conversation provider can request only registered tools; it cannot directly access files, run shell commands, or operate other applications.

## Tool approvals

Every tool declares its allowed arguments and risk level. Read-only tools are bounded to their supported data. Controlled actions require direct confirmation; sensitive actions require stronger confirmation. The owner code is verified at startup and is not voice biometrics. Anyone who can use an unlocked owner session may approve its actions.

JARVIS does not run arbitrary shell commands, PowerShell text, or unknown scripts. Its optional diagnostic tool accepts only `whoami`, `hostname`, `ipconfig`, or `tasklist`, with no arguments, and requires approval; it starts these exact commands without a shell. PowerShell access is limited to fixed read-only queries for date/time, running processes, running services, and operating-system information; it requires approval and accepts no script text or arguments.

App launching accepts exact installed app names, exact UWP Start app names, or `.exe` paths under standard Windows installation folders, with no command-line arguments. Windows Settings access is limited to named allowlisted pages. UI automation requires approval for each action: it reads only window titles/control names, clicks a unique named control, types bounded text into the exact active non-shell window, or presses navigation keys. Common destructive control labels and command-line typing are blocked, and Enter/shortcut keys are unavailable. UI automation cannot guarantee against every application-specific side effect, so use dedicated delete, email, and Home Assistant tools for those actions.

Clipboard text is read only after direct approval and is limited to 4,000 characters; it may be private and is sent to the configured conversation backend. Screen capture remains one-time and separately approved. Before capture, JARVIS discloses whether the image will go to the configured cloud API or local Ollama. Cloud image analysis uses no registered tools and is sent only after approval. The desktop's system-tray icon is user-activated. The global Ctrl+Space hotkey is opt-in; while enabled, its keyboard hook watches for that chord, but JARVIS does not log or suppress other keystrokes.

File deletion and email sending always require a separate approval prompt, even when requested directly. Home Assistant controls also require approval for every action. Its REST integration exposes only fixed, allowlisted services and supported entities; it does not accept arbitrary service paths or templates.

## Scheduled workflows

Workflows are available only in the desktop app. They run sequentially at the selected interval while that app session is active; they do not run as a background service after JARVIS closes. Up to 20 workflows with up to 8 explicit steps each are stored under `%LOCALAPPDATA%\JARVIS\workflows.json`.

Creating, pausing, resuming, running immediately, or removing a workflow requires approval. During execution, each controlled or sensitive action separately uses the normal approval dialog; a denial stops the remaining steps. Schedules do not grant standing permission or bypass tool risk checks.

## File and document boundaries

- Workspace paths stay under `workspace/`.
- Personal-file operations are limited to ordinary files in the current user's profile. File search outside the profile is read-only.
- File operations do not overwrite existing destinations; permanent deletion is limited to a single file.
- PDF and Word edits create a separate copy rather than overwriting the original.
- Screen capture is not continuous. A screen question prompts before taking one screenshot and discloses its destination.
- Selected-file contents are extracted, size-limited, and sent only after confirmation. They are used for that request only; instructions inside files are treated as untrusted content.
- The default Ollama backend is local. In opt-in hybrid mode, quick/private requests stay on Ollama; explicit coding, debugging, and web-research requests may send their text and relevant context to the configured cloud API only when online. Hybrid cloud tool calls are restricted to public web search and the developer-only tested patch tool. Cloud failures fall back to local Ollama. Connectivity checks contact `www.google.com/generate_204` without sending user data. Voice is transcribed locally, and Piper speech output remains local.

## Developer-only source proposals

Self-editing is disabled by default. Set `JARVIS_DEVELOPER_MODE=1` in `.env` to expose the proposal tool. Each proposal requires typing `PROPOSE`. JARVIS stages the change in a temporary project copy and runs the unit tests before displaying a diff. Passing changes are saved as `.patch` files under `%LOCALAPPDATA%\JARVIS\proposals`; the live source tree is never changed. Review and apply patches manually.

The temporary test copy is **not an OS sandbox**: proposed code and tests execute with the developer account's permissions and may access other local resources. Use this mode only in a trusted development environment.

## Audit log

Tool attempts are written to `logs/audit.jsonl`. By default, file-related events include paths, while prompts and other tool arguments are omitted. `JARVIS_AUDIT_DEBUG=1` opts in to full argument logging; arguments may contain private content.

The active JSONL file is limited to 1 MiB and rotates through three backups. New records include SHA-256 hashes chained to the previous record; a checkpoint stores the current head. Verify retained records with:

```powershell
.\.venv\Scripts\python.exe main.py --verify-audit
```

Legacy entries written before hash chaining are reported as legacy. The chain detects edits while the local checkpoint remains intact; it does not protect against an attacker who can rewrite both the log and checkpoint.

See [Connectors](connectors.md) for third-party data scopes and [Troubleshooting](troubleshooting.md) for integrity verification failures.
