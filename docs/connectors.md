# Connectors and integrations

JARVIS only accesses services through explicitly registered integrations. Install packages in the project virtual environment:

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[ai]"
```

The `ai` extra is required for OpenAI, Anthropic, Gemini, and llama.cpp-compatible conversation backends. Ollama is the default and does not require these SDKs or a paid API key.

## Conversation providers

Set `JARVIS_BACKEND` in `.env`, configure the provider's key/model, and restart JARVIS:

| Backend | Configuration |
| --- | --- |
| `ollama` | Local service at `127.0.0.1:11434`; set `JARVIS_OLLAMA_MODEL` if needed |
| `openai` | `OPENAI_API_KEY`; optional `JARVIS_OPENAI_MODEL` |
| `anthropic` | `ANTHROPIC_API_KEY`; optional `JARVIS_ANTHROPIC_MODEL` |
| `gemini` or `google` | `GEMINI_API_KEY`; optional `JARVIS_GEMINI_MODEL` |
| `llamacpp` | Local llama.cpp server and `JARVIS_LLAMACPP_MODEL`; optional loopback URL and API key |

For llama.cpp, bind its server to loopback, for example:

```powershell
llama-server -m "%USERPROFILE%\models\your-model.gguf" --host 127.0.0.1 --port 8080
```

JARVIS rejects non-loopback llama.cpp endpoints. See the [llama.cpp server guide](https://github.com/ggml-org/llama.cpp/tree/master/tools/server).

Cloud providers receive the conversation text, recent chat history, and tool results used to answer. Screen analysis is currently supported only by a local Ollama vision model.

## Spotify

Spotify features can search the signed-in user's Liked Songs and request playback for a selected result. Setup:

1. Create a personal app in the [Spotify Developer Dashboard](https://developer.spotify.com/dashboard).
2. Add `http://127.0.0.1:8765/callback` as a Redirect URI.
3. Set `SPOTIFY_CLIENT_ID` in `.env` and restart JARVIS.
4. Say `connect Spotify` and approve the consent screen.

JARVIS uses PKCE and requests `user-library-read` and `user-modify-playback-state`. Refresh tokens are protected using Windows DPAPI. Playback requires an active Spotify device and Premium; Spotify Developer Mode may also require the app owner to have Premium. Playback requests require a separate visible approval. See Spotify's [PKCE guide](https://developer.spotify.com/documentation/web-api/tutorials/code-pkce-flow) and [playback endpoint](https://developer.spotify.com/documentation/web-api/reference/start-a-users-playback).

## Gmail

1. Create a Google Cloud **Desktop app** OAuth client and enable the Gmail API.
2. Set `GMAIL_CLIENT_ID` and `GMAIL_CLIENT_SECRET` in `.env`.
3. If requested by your client setup, add `http://127.0.0.1:8766/callback` as the local redirect.
4. Restart JARVIS, say `connect Gmail`, and complete Google's consent flow.

JARVIS requests only `gmail.readonly` and `gmail.compose`. Google desktop clients are public clients; their client secret is not confidential. Search and reading are read-only. Draft creation and every send require visible approval of the recipient, subject, and body. Refresh tokens are encrypted with Windows DPAPI. Google may display an unverified-app warning for personal testing apps.

## Slack

1. Create a Slack app and add `http://127.0.0.1:8767/callback` as its OAuth redirect URL.
2. Enable the user scope `search:read`.
3. Set `SLACK_CLIENT_ID` and `SLACK_CLIENT_SECRET` in `.env`.
4. Restart JARVIS, say `connect Slack`, and approve the requested scope.

Slack access is read-only message search, limited to what the authorized user can search. JARVIS does not post, edit, delete, or manage Slack messages. Tokens are encrypted with Windows DPAPI.

## Home Assistant

1. Create a dedicated Home Assistant user for JARVIS and generate a long-lived access token for that account.
2. Set `HOME_ASSISTANT_URL` to the server origin (for example `http://homeassistant.local:8123`) and `HOME_ASSISTANT_TOKEN` to the token in `.env`.
3. Restart JARVIS. Ask it to list supported Home Assistant entities to see their exact IDs.

The token is not stored in JARVIS logs. Keep `.env` private; Home Assistant tokens grant the permissions of their account. Plain HTTP is accepted only for local/private-network hosts; use HTTPS for remote hosts. Redirects are refused.

JARVIS can read states and list only lights, switches, fans, climate entities, scenes, scripts, and automations. Every control requires direct confirmation. Supported controls are light/switch/fan on, off, and toggle; climate HVAC modes reported by the entity and temperatures limited to 18–27 °C or 64–80 °F; activation of a selected scene or script; and triggering a selected automation. It does not expose arbitrary Home Assistant services, templates, or URLs.

Entity names and states returned by Home Assistant tools, plus the details of proposed controls, are included in conversation context. A configured cloud conversation provider may receive them; use a local provider if that is not acceptable.

See [Security model](security-model.md) for approval behavior and [Setup](setup.md) for extras and environment configuration.
