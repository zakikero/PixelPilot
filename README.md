# PixelPilot

PixelPilot is a local voice assistant for an arcade cabinet. It uses Pipecat
with Whisper for speech recognition, Ollama for the language model, and Kokoro
for spoken responses. SmallWebRTC provides browser audio by default; local
microphone and speaker audio is also supported.

## Quick start

Install Python 3.11 or newer, [uv](https://docs.astral.sh/uv/), and
[Ollama](https://ollama.com/download). See [setup instructions](docs/SETUP.md)
for system dependencies and GPU configuration.

Start Ollama in a separate terminal with `ollama serve` if it is not already
running. From the repository root:

```bash
cd bot
uv sync --locked
cp .env.example .env
ollama pull llama3.2:3b
```

Edit [bot/config.yaml](bot/config.yaml) for local audio, browser WebRTC, and the
SeaWolf Unity client. This sets models, Whisper CPU/CUDA mode, language, wake
phrase, and Unity actions. Settings are validated before model startup. Keep
optional secrets and environment overrides in
`bot/.env`.

## Run

From `bot/`:

```bash
uv run bot.py             # WebRTC (default)
uv run bot.py --profile compact  # Smaller multilingual Whisper, CPU INT8
uv run bot.py --language en     # English default; explicit client language wins
uv run --extra local bot.py -t local # Host microphone and speakers
```

For WebRTC, open **http://localhost:7860/client/**, connect, and allow microphone
access, or use the native SeaWolf client. The shared configuration keeps the
conversation available through muted gameplay and enables Unity actions. One
active/starting conversation is admitted per process. A second connection is
closed without loading another set of models.

For local audio, run `uv run --extra local audio_devices.py` and set the matching device
indexes in `bot/config.yaml`. Stop the bot before switching transports.

Sessions support French (`fr`, `ff_siwis`) and English (`en`, `af_heart`). The
language selects recognition, response instructions, voice, and tool messages
together. French is the default. Runtime `set-language` messages apply a new
profile after the current turn finishes, without reconnecting. Set
`--language en`, `PIXELPILOT_LANGUAGE=en`, or `language.default` to test without
Unity; a client can override the default with `request_data.language` in its
existing WebRTC offer. See [language setup and tests](docs/LANGUAGE_ROUTING.md).

On a compatible Unity client, explicit spoken English/French requests update the
existing cabinet setting and reuse runtime switching. Observed launcher/game
snapshots supply current context for subsequent replies. See the
[implementation and validation report](docs/PLAYER_CONTEXT_IMPROVEMENT/IMPLEMENTATION_REPORT.md).

WebRTC launch uses the shared profile. Its terminal shows INFO-level `USER:`
transcripts and `AGENT:` responses with timestamps and session IDs;
interrupted responses are marked. See [conversation logging](docs/SETUP.md#conversation-logs-for-seawolf)
for examples and the opt-out setting. Restart the bot after updating the branch.

[bot/pixelpilot/cli.py](bot/pixelpilot/cli.py) handles configuration, startup, and the two audio
transports. [bot/pixelpilot/voice_pipeline.py](bot/pixelpilot/voice_pipeline.py) builds and runs the
shared conversation pipeline.

## Ollama context and conversation history

Each request starts with the applied language's system instructions and all four game
guides. Recent conversation follows. Pixel Pilot adds the language reminder and the
latest Unity location to the outgoing copy of the player's question. For example,
after entering Hunt, “How do I aim?” travels with the current game ID
`sea_wolf_hunt`. The saved transcript contains just the player's words. This order
lets Ollama reuse a matching prompt prefix across scene changes. Trimming history
or changing the applied language can shorten that prefix.

| Setting in `bot/config.yaml` | Default | What it controls |
| --- | --- | --- |
| `history.max_user_turns` | 4 | Player turns retained, including the current turn |
| `history.max_messages` | 20 | Messages retained across those turns, including tool calls and results |
| `history.max_characters` | 4500 | Size of the serialized chat history before adding the managed system prompt and per-turn note |
| `history.idle_reset_secs` | 120 | Idle interval after which generation keeps only the latest turn |
| `ollama.max_tokens` | 256 | Maximum generated reply length in tokens |

Pixel Pilot drops older complete turns to fit the history limits. Ollama controls the
model's overall context window. Run `ollama ps` on the serving PC while the model is
loaded to check its allocated `CONTEXT`. Allow room for the fixed instructions,
chat history, tool schemas, per-turn note and generated reply when tuning history.

## Docker

See [Docker deployment](docs/DOCKER.md) for runtime config mounts, WebRTC networking,
GPU/CPU options, and automatic GitLab registry publishing on pushes to main.

## Documentation

- [Player context improvement plan](docs/PLAYER_CONTEXT_IMPROVEMENT/README.md) — implementation steps for spoken language requests and dynamic launcher/game context across PixelPilot and Unity.

- [Speech in noisy rooms](docs/NOISY_SPEECH.md) — far-field microphones, background voices, optional voice isolation, and measured limits.
- [Optimization report](docs/OPTIMIZATION_REPORT.md) — implemented changes, evidence, tradeoffs, and remaining limits.
- [Setup](docs/SETUP.md) — installation, hardware, transport integration, and verification.
- [Language routing](docs/LANGUAGE_ROUTING.md) — English/French flags, configuration migration, and tests without Unity.
- [Unity runtime language integration](docs/UNITY_RUNTIME_LANGUAGE.md) — message and acknowledgement formats, input handling, retries, and Unity acceptance checks.
- [Docker launcher plan](docs/DOCKER_LAUNCHER_PLAN.md) — planned host checks, Ollama preparation, and tmux startup workflow.
- [SeaWolf Unity client](docs/UNITY_CLIENT.md) — launcher address switching, Unity actions, Quest/WSL setup, and validation limits.
- [Performance](docs/PERFORMANCE.md) — latency measurements and optimization ideas.
- [Failsafe](docs/FAILSAFE.md) — observed errors and proposed recovery behavior.
- [TODO](docs/TODO.md) — planned and completed work.

## Tests

From `bot/`:

```bash
uv run python -m unittest discover -s tests -v
uv run --extra local python -m unittest discover -s tests -v # Include local audio checks
uv run --no-sync ruff check .
uv run --no-sync pyright
```

`uv run bot.py --check` validates settings and checks that the configured Ollama
model is installed. It does not load models or prove inference readiness.
