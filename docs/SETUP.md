# Development setup

## Prerequisites

- Python 3.11 or newer
- A microphone and audio output device
- [Ollama](https://ollama.com/download) installed locally
- `uv` installed:

For the local audio setup on Ubuntu or Debian:

```bash
sudo apt update
sudo apt install -y build-essential python3-dev portaudio19-dev libsndfile1 ffmpeg
```

Linux and macOS:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

Windows PowerShell:

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

Restart the terminal after installation and verify the tools:

```bash
uv --version
python --version
ollama --version
```

## Install the project

From the repository root:

```bash
cd bot
uv sync --locked
cp .env.example .env
```

`uv sync --locked` installs the browser pipeline: Pipecat, Faster Whisper,
Kokoro, and Ollama support. Local PortAudio and RNNoise dependencies are optional:

```bash
uv sync --locked --extra local
```

Use `uv run --extra local ...` for local audio commands. Plain `uv run` selects
the browser dependencies and can remove optional packages during synchronization.
The device utility uses the same PyAudio binding as the local transport.
Run the remaining commands from the `bot` directory.

Non-secret settings such as model names, audio device selection, and CUDA/CPU
mode are stored in `bot/config.yaml`. The loader validates required sections,
types, finite numeric limits, wake phrases, and CPU/compute compatibility.
`--config /path/config.yaml` or `PIXELPILOT_CONFIG` selects another configuration.
`OLLAMA_BASE_URL` overrides `ollama.host`; `LOG_LEVEL` overrides the log level.
Process environment variables take precedence over `bot/.env`.

The default environment uses French Whisper recognition, Kokoro's `ff_siwis`
voice with `fr-FR`, and the local Ollama `llama3.2:3b` model. English selects
Whisper `en` and Kokoro `af_heart` / `en-US`. Both profiles are configured under
`language.profiles`; `language.default` is `fr`. Test with `--language en` or
`--language fr`, including local audio. An explicit WebRTC client flag overrides
the server default. See [language routing](LANGUAGE_ROUTING.md) for the contract,
configuration migration, and speech/WebRTC tests that do not require Unity.
For language changes during an existing connection, see the
[Unity runtime language integration guide](UNITY_RUNTIME_LANGUAGE.md).

The standard profile keeps Whisper `large-v3-turbo`. To use the smaller
multilingual `base` recognizer on CPU INT8:

```bash
uv run bot.py --profile compact
```

`PIXELPILOT_PROFILE=compact` is equivalent. The profile changes recognition,
not the configured Ollama model. Compare game names, accents, and background
noise before selecting it for a cabinet. Its first run downloads the model
if it is not cached; selecting a profile does not delete other cached models.

## Set up Ollama

Install Ollama on the machine that will host the language model. On Linux or
WSL, install it with:

```bash
curl -fsSL https://ollama.com/install.sh | sh
```

Start the Ollama server in its own terminal:

```bash
ollama serve
```

In another terminal, download the model configured in `bot/config.yaml`:

```bash
ollama pull llama3.2:3b
```

Verify that the server is responding and the model is available:

```bash
curl http://localhost:11434/api/tags
ollama list
uv run bot.py --check
```

The bot connects to Ollama at `http://localhost:11434/v1`, as configured in
`bot/config.yaml`. If Ollama runs on another machine, change the `ollama.host`
value to that machine's reachable Ollama URL. The Ollama server must be
configured to listen on an address reachable by the bot.

## Whisper hardware configuration

The last runtime review found a CUDA initialization failure and an invalid
Whisper language setting. See [FAILSAFE.md](FAILSAFE.md) for the observed errors
and recommended fixes. The installation guidance below should be checked
against the target machine's driver and CUDA requirements.

### CUDA GPU support

The current `config.yaml` uses CPU inference with INT8. To switch to CUDA on
WSL, an NVIDIA driver with WSL support must be installed on Windows; the driver
is not installed by `uv`. First check that the GPU is visible inside WSL:

```bash
nvidia-smi
```

Install the CUDA libraries used by `faster-whisper` into the project
environment. These packages are for CUDA 12, which is the runtime expected by
the current `ctranslate2` dependency:

```bash
uv pip install "nvidia-cublas-cu12" "nvidia-cudnn-cu12==9.*"
```

Expose those libraries to the current shell and verify CUDA through
`ctranslate2`:

```bash
CUDA_LIB_DIRS="$(find "$PWD/.venv/lib" -type d \( -path '*/nvidia/cublas/lib' -o -path '*/nvidia/cudnn/lib' \) -print | paste -sd:)"
export LD_LIBRARY_PATH="${CUDA_LIB_DIRS}${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
uv run --no-sync python -c "import ctranslate2; print(ctranslate2.get_cuda_device_count())"
```

The command must print at least `1`. If `nvidia-smi` fails, follow the GPU
diagnostics in [FAILSAFE.md](FAILSAFE.md) to check driver exposure before
changing the Windows driver. If the CUDA count is zero or the bot reports a
missing `libcublas.so` or `libcudnn.so`, use the CPU configuration below.

After installing the matching libraries, configure `bot/config.yaml`:

```yaml
whisper:
  device: cuda
  compute_type: float16
```

If the required CUDA libraries are unavailable, set these values to
`device: cpu` and `compute_type: int8` in `config.yaml`. Packages installed with
`uv pip install` are not declared dependencies and an exact `uv sync` can remove
them. Use `uv run --no-sync` with this manually provisioned GPU environment, or
declare and lock a tested CUDA dependency group before deployment.

Download the configured Whisper model before the first conversation:

```bash
uv run python -c "from faster_whisper import WhisperModel; WhisperModel('large-v3-turbo', device='cuda', compute_type='float16')"
```

For CPU mode, change `device='cuda'` to `device='cpu'` and
`compute_type='float16'` to `compute_type='int8'` in that command.

The model is cached after this command. Kokoro downloads its voice model on
first use.

## Run the voice bot

Start Ollama in a separate terminal if it is not already running:

```bash
ollama serve
```

From the `bot` directory, select a transport:

| Command | Audio devices |
| --- | --- |
| `uv run bot.py` | Browser over SmallWebRTC (default) |
| `uv run bot.py -t webrtc` | Browser over SmallWebRTC (explicit) |
| `uv run --extra local bot.py -t local` | Host microphone and speakers |

Both transports use the same Whisper → Ollama → Kokoro pipeline. Stop the
running bot before starting it in the other mode.

For WebRTC, open **http://localhost:7860/client/**, connect, and allow microphone
access. Select audio devices in the browser; the `audio` indexes in
`config.yaml` are used only in local mode. A Windows browser can provide the
audio while the bot runs in WSL.

Each WebRTC connection creates a fresh conversation and loads its own models.
Only one starting or active browser session is admitted per process. A second
peer is disconnected without constructing another model pipeline. Disconnecting stops that session
while leaving the HTTP server available for a new connection.

For local audio, inspect the host's devices first:

```bash
uv run --extra local audio_devices.py
```

Set `audio.input_device_index` and `audio.output_device_index` in
[config.yaml](../bot/config.yaml) before running `uv run --extra local bot.py -t local`.

On WSLg, successful PortAudio discovery can print ALSA/JACK errors while
probing unused backends, even when microphone input and replies work. This is
[known probe noise](https://github.com/PortAudio/portaudio/issues/163).
Local mode quiets only successful transport construction; initialization
exceptions replay the captured diagnostics. Stream-opening and runtime errors
remain visible. The bot uses system PortAudio and the original device indexes.

Say one of the configured `wake.phrases` followed by your question. Set
`wake.enabled: false` to converse without the wake phrase.

To change the WebRTC HTTP port:

```bash
uv run bot.py --port 7861
```

## Connecting a launcher or another client

On the `feature/seawolf-pipecat-webrtc` companion branches, run `uv run bot.py`
from `bot` for either connection mode. In Unity choose **SeaWolf → Voice →
Connection Mode → Same Computer** for a client on the same host, or **Quest to
Laptop (LAN)** for a separate Quest/laptop pair. Same-computer mode uses
`http://127.0.0.1:7860/api/offer`; LAN mode uses the laptop's selected LAN host
with the same port/path. This branch uses the shared configuration
and listens on port 7860, so no different server command is needed. See
[the two-mode quick start](UNITY_CLIENT.md) for choosing the laptop address,
Quest build policy, and the required TCP/UDP route.

For the native SeaWolf Unity client, persistent muted sessions, and Quest/LAN
networking, see [SeaWolf Unity client](UNITY_CLIENT.md).


The Pipecat runner provides signaling and the test UI. A custom Pipecat client
should use `@pipecat-ai/small-webrtc-transport`, paired with this server's
SmallWebRTC transport. The endpoints are:

| Endpoint | Purpose |
| --- | --- |
| `GET /client/` | Prebuilt browser voice client |
| `GET /status` | HTTP availability and selected transport; model readiness is not checked |
| `POST /start` | Start a WebRTC session (`{"transport": "webrtc"}`) |
| `POST /api/offer` | Exchange the SDP offer and answer |
| `PATCH /api/offer` | Send additional ICE candidates |

For local development, serve your client and bot from localhost. For a client
on another machine, the browser page needs HTTPS for microphone access, and
both peers need a reachable media path. An HTTP tunnel alone does not carry
the WebRTC media. In WSL, localhost HTTP forwarding also does not guarantee
UDP/ICE reachability from another machine.

The runner accepts STUN/TURN configuration through `--ice-servers` or the
`PIPECAT_ICE_SERVERS` environment variable; see
[`.env.example`](../bot/.env.example). STUN helps discover a public address;
TURN relays media when direct connections fail.
Bind with `--host 0.0.0.0` only when you intend to allow remote access. The
development runner is not an authenticated public deployment.

## Verify a conversation

1. Start Ollama, then run `uv run bot.py` (WebRTC is the default).
2. Open `/client/`, connect, and grant microphone access.
3. Say a configured wake phrase followed by "introduce yourself". Check the
   reply through the browser. For transcript logs, set `logging.log_conversations`
   to `true` and use `LOG_LEVEL=DEBUG`. Upstream DEBUG logs can also include prompts.
4. Disconnect. The terminal should report that the conversation is stopping.
5. Reconnect and ask another question to check that a fresh session works.

For the transport-selection and startup-failure regression tests:

```bash
uv run python -m unittest discover -s tests -v
uv run --extra local python -m unittest discover -s tests -v
uv run --no-sync ruff check .
uv run --no-sync ruff format --check .
uv run --no-sync pyright
```

The tests inject inference failures, stalled HTTP streams, cancellation, busy
sessions, invalid settings, and local device/write failures without downloading
models or opening physical audio devices. The GitHub Actions workflow runs both
dependency selections; the local audio selection also runs type checks.

For a real synthetic speech turn with cached models and a running Ollama server:

```bash
HF_HUB_OFFLINE=1 uv run verify_runtime.py --profile compact
```

`--ollama-model MODEL` tests another installed model without editing `config.yaml`.
The replay uses the real VAD, wake phrase, Whisper, Ollama, Kokoro, and output
buffering. It captures audio in memory and does not access a microphone or
speaker. Its response delay is a software estimate from one synthetic utterance;
it excludes WebRTC media and does not establish real-world recognition accuracy.
The report also gives a deterministic HTTP fixture command for isolating speech
plumbing when the real model server cannot complete an inference. That check
uses a fixed reply and is labelled separately from real Ollama verification.

## Runtime limits and recovery

For background conversations and microphones a metre or more from the player,
see [speech in noisy rooms](NOISY_SPEECH.md). `audio.input_filter` selects one
server filter for either transport: `auto` preserves the previous behavior,
`none` bypasses server filtering, `rnnoise` suppresses room noise, and `voxlock`
isolates a player using an explicit clean voice sample. Browser RNNoise uses
`--extra denoise`; VoxLock uses `--extra isolation`. Local voice isolation needs
both `--extra local --extra isolation`.

The default silence-based turn strategy uses one upstream Silero detector.
`turns.stop_strategy: smart_turn` restores semantic turn detection when its
additional model inference is acceptable. `turns.speech_timeout_secs` controls
the silence policy; the wake timeout is a separate inactivity window.

Whisper allows one running inference and two pending segments, with a
30-second limit on continuous speech. Overload ends the session with an explicit
failure instead of silently discarding words or continuing to allocate memory.
Increase these limits deliberately for longer dictation or slower hardware.
Backlogged transcripts are combined, up to three segments by default, so a slow
recognizer can deliver a queued wake phrase and its question together. The
supplied wake list accepts the observed `hey see wolf` spelling as well as
`hey Sea wolf`.

Ollama has a 3-second connect timeout, 15-second per-I/O timeout, one initial
request retry, and a 60-second deadline for the complete streamed generation.
It does not replay a partially streamed reply. Adjust these for cold and warm
target-machine measurements. The 90-second heartbeat window must exceed the
generation deadline by at least five seconds.

Prompts keep at most 24 messages and 24,000 serialized characters at each
generation request. Old complete user turns are discarded together, including
tool exchanges. An oversized newest turn is rejected. These are history limits,
not exact tokenizer counts or a complete bound on native model memory.

Local listening has no inactivity expiry. Browser expiry defaults to 300 seconds
and can be disabled with `runtime.webrtc_idle_timeout_secs: null`. An unusable
processor or missing heartbeat cancels the session; local mode exits unsuccessfully
after cleanup. The browser server remains available for a new connection.

Service metrics are collected by default; `LOG_LEVEL=DEBUG` prints them. See
[the optimization report](OPTIMIZATION_REPORT.md) for evidence and limitations.
The optional [systemd user service](../deploy/pixelpilot.service) adds bounded
process restarts. Adjust its paths, validate local audio, then install it manually
if desired; it is not installed by the project.

## Container

The Dockerfile builds a browser-only Python slim image. From the repository root:

```bash
docker build -t pixelpilot bot
docker run --rm -p 7860:7860 \
  --add-host=host.docker.internal:host-gateway \
  -e OLLAMA_BASE_URL=http://host.docker.internal:11434/v1 \
  -v "$PWD/bot/config.yaml:/config/config.yaml:ro" \
  -v pixelpilot-cache:/home/appuser/.cache \
  pixelpilot
```

The image does not contain the YAML configuration file. It is mounted from the
host on every launch, so edits take effect after restarting the container.
The same file is used for local audio, browser WebRTC, and the Unity client.

The configured model must exist on the reachable Ollama server. The named cache
volume reuses model downloads between containers. The image health check probes
HTTP liveness at `/status`; `--check` separately verifies model inventory. Neither
proves successful inference. Pin a tested `PYTHON_IMAGE` digest for a release.
The image has not been built or tested in the optimization environment because
Docker Desktop integration is unavailable in WSL.

## Pipecat Context Hub (optional)

Context Hub gives coding agents searchable Pipecat documentation and examples.
It is a developer tool and is not installed by `uv sync`:

```bash
uv tool install "pipecat-ai[cli]"
pipecat context-hub install
pipecat context-hub refresh --framework-version latest
```

Restart VS Code after installation so the MCP server is loaded.

## References

- [Pipecat documentation](https://docs.pipecat.ai/)
- [Pipecat examples](https://github.com/pipecat-ai/pipecat-examples)


## Conversation logs for SeaWolf

Plain `uv run bot.py` uses `bot/config.yaml`, which enables readable
conversation transcripts at the normal INFO log level. Restart the running bot
after updating the branch/configuration. Keep its terminal open while testing
Unity or Quest. A typical conversation looks like this (illustrative text):

```text
2026-11-02 15:20:01.100 | INFO     | session=12ab34cd56ef | USER: "Bonjour, quels jeux sont disponibles ?"
2026-11-02 15:20:04.200 | INFO     | session=12ab34cd56ef | AGENT: "Tu peux jouer à Sea Wolf Classic, Reborn ou Escape."
2026-11-02 15:20:08.300 | INFO     | session=12ab34cd56ef | AGENT (interrupted): "Pour commencer..."
```

`USER` is the finalized recognized text added to the language model's context:
check this line first when a game name or spoken question is misunderstood.
`AGENT` is the completed response transcript from the assistant aggregator after
TTS/transport output, rather than a stream of individual model tokens.
Interruptions are marked, including interruptions before a complete text segment.
Kokoro has no word timestamps, so an interrupted transcript can omit a partially
played sentence; these logs do not prove that the headset speaker was audible.

Each line has a timestamp and session ID; startup logs use `session=-` until a
conversation exists. Newlines and control characters in transcript text are
escaped so one turn remains one terminal line. This feature does not write audio
recordings, create transcript files, or dump the model's complete context/system
instructions. DEBUG service logs can be more verbose; INFO is sufficient here.

To turn these transcript lines off, set `logging.log_conversations: false` in
`bot/config.yaml` and restart the bot. `LOG_LEVEL=WARNING` or higher hides INFO
transcripts even when conversation logging is enabled.
