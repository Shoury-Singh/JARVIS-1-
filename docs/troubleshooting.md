# Troubleshooting

## Ollama is unavailable or the model is missing

1. Start Ollama for Windows.
2. Confirm the configured model is installed:

   ```powershell
   ollama list
   ollama pull qwen3.5:2b
   ```

3. Check `JARVIS_OLLAMA_URL` and `JARVIS_OLLAMA_MODEL` in `.env`. The default endpoint must remain on `127.0.0.1:11434`.
4. Restart JARVIS after editing `.env`.

## Provider SDKs are missing

Install the `ai` extra into the project virtual environment:

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[ai]"
```

Ollama does not require this extra. Cloud providers also require the relevant API key; see [Connectors](connectors.md).

## Voice or wake-word setup

Install voice dependencies into the venv, then download the voices using the same interpreter:

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[voice,wake]"
.\.venv\Scripts\python.exe -m voice.download_models
```

Check that Windows has a working microphone and that microphone access is enabled. Wake detection is affected by background/game audio. The built-in wake phrase is “Hey Jarvis.” A voice model download or transcription model may take time on its first run.

## Screen capture or attachments

Install the relevant extras:

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[desktop,pdf,documents]"
```

Screen analysis requires a local vision-capable Ollama model; it does not use cloud vision. Selected file text is shared only after confirmation. PDF scanned-image pages may have no extractable text because OCR is not provided.

## PDF or Word support missing

Install `pdf` for PDF inspection and basic operations, or `documents` for Word `.docx` support and PDF editing:

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[pdf,documents]"
```

The `documents` extra includes PDF dependencies, so `pdf` is only needed separately if you want the PDF feature group without Word support. See [Setup](setup.md#optional-python-extras).

## Audit verification

Run the verifier from the project directory:

```powershell
.\.venv\Scripts\python.exe main.py --verify-audit
```

Legacy records predate hash chaining and are identified in the output. If verification reports a broken chain or checkpoint mismatch, preserve the log and checkpoint for review; do not delete or rewrite them before investigating. The hash chain is not a defense against an attacker who can replace both files.

## Run tests

Use the project venv:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

See [Setup](setup.md) for install instructions and [Security model](security-model.md) for audit and permission behavior.
