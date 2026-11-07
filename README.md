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

Edit [bot/config.seawolf.yaml](bot/config.seawolf.yaml) for the default SeaWolf
WebRTC profile, or [bot/config.yaml](bot/config.yaml) for local audio. These set
models, Whisper CPU/CUDA mode, language, and the wake phrase. Settings are
validated before model startup. Keep
optional secrets and environment overrides in
`bot/.env`.

## Run

From `bot/`:

```bash
uv run bot.py             # WebRTC (default)
uv run bot.py --profile compact  # Smaller multilingual Whisper, CPU INT8
uv run --extra local bot.py -t local # Host microphone and speakers
```

For WebRTC, open **http://localhost:7860/client/**, connect, and allow microphone
access, or use the native SeaWolf client. Plain startup uses the SeaWolf profile:
no wake phrase and no idle conversation expiry. One active/starting conversation
is admitted per process. A second connection is closed without loading another
set of models. Alternate profiles can set their own idle timeout.

For local audio, run `uv run --extra local audio_devices.py` and set the matching device
indexes in `bot/config.yaml`. Stop the bot before switching transports.

Plain WebRTC launch selects the SeaWolf profile. Its terminal shows INFO-level
`USER:` transcripts and `AGENT:` responses with timestamps and session IDs;
interrupted responses are marked. See [conversation logging](docs/SETUP.md#conversation-logs-for-seawolf)
for examples and the opt-out setting. Restart the bot after updating the branch.

[bot/bot.py](bot/bot.py) handles configuration, startup, and the two audio
transports. [bot/voice_pipeline.py](bot/voice_pipeline.py) builds and runs the
shared conversation pipeline.

## Docker

See [Docker deployment](docs/DOCKER.md) for runtime config mounts, WebRTC networking,
GPU/CPU options, and automatic GitLab registry publishing on pushes to main.

## Documentation

- [Speech in noisy rooms](docs/NOISY_SPEECH.md) — far-field microphones, background voices, optional voice isolation, and measured limits.
- [Optimization report](docs/OPTIMIZATION_REPORT.md) — implemented changes, evidence, tradeoffs, and remaining limits.
- [Setup](docs/SETUP.md) — installation, hardware, transport integration, and verification.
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
