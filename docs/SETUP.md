# PixelPilot setup

## Install

Use Python 3.11–3.13, uv, and Ollama. Install the locked Python dependencies
from `bot/`:

```sh
uv sync --locked --python 3.12
ollama pull llama3.2:3b
```

Start `ollama serve` separately if needed. `uv run bot.py --check` validates
the configuration and checks that the configured model is listed by Ollama.
Whisper and Kokoro load when a conversation starts. The first session needs
access to download uncached model weights.

For host audio on Ubuntu or Debian, install the PortAudio build headers and
Python development headers, then add the optional local dependencies:

```sh
sudo apt install build-essential python3-dev portaudio19-dev
uv sync --locked --python 3.12 --extra local
```

The browser and Unity transports use their own capture and playback devices.
The `audio.input_device_index` and `audio.output_device_index` settings
apply to the local transport.

## Configuration

The shared settings are in [bot/config.yaml](../bot/config.yaml). To use a
different YAML file, pass `--config /path/to/config.yaml`. Keep the existing
sections when editing a copy. Relative speaker sample and isolation model
paths resolve against `bot/`.

Copy [.env.example](../bot/.env.example) to `.env` if you need per-machine
overrides in `bot/`. Environment variables already set in the process take
precedence over `.env`. Supported overrides include:

| Variable | Effect |
| --- | --- |
| `OLLAMA_BASE_URL` | Ollama's OpenAI-compatible base URL, including `/v1` |
| `PIXELPILOT_PROFILE` | Default inference profile, `standard` or `compact` |
| `PIXELPILOT_LANGUAGE` | Default voice language, `fr` or `en` |
| `LOG_LEVEL` | Console log level |
| `PIPECAT_ICE_SERVERS` | SmallWebRTC STUN/TURN configuration |

The default Ollama URL is `http://localhost:11434/v1`. If Ollama runs
elsewhere, use a reachable address in `ollama.host` or the environment
override and install the configured model on that server.

### CPU and CUDA recognition

`--profile compact` selects multilingual Whisper `base` with CPU INT8.
The checked-in standard profile selects `large-v3-turbo` with CUDA INT8.
To run the larger model on CPU, set `whisper.device: cpu` and
`whisper.compute_type: int8` in your YAML and use the standard profile.

On native Windows x64 and Linux x86-64, the lockfile supplies NVIDIA cuBLAS
for CUDA 12 and cuDNN 9 as Python wheels. PixelPilot makes these libraries
available to CTranslate2 before creating the CUDA recognition service. Install
a compatible NVIDIA driver and run `nvidia-smi` on the host where the agent
runs, including inside WSL when applicable. Try a spoken exchange to verify
GPU inference. Select the compact profile for CPU speech recognition.
[Native GPU deployment](ARCHITECTURE.md#native-nvidia-deployment) ·
[Windows installation guide (French)](../GUIDE_INSTALLATION_PIXELPILOT.md)

## Start a transport

Run these commands from `bot/`:

| Transport | Command |
| --- | --- |
| Browser on this computer | `uv run bot.py --profile compact --host 127.0.0.1` |
| Browser or Unity, standard profile | `uv run bot.py` |
| Host microphone and speakers | `uv run --extra local bot.py -t local --profile compact` |

For WebRTC, the default bind is `0.0.0.0:7860`. The browser client is at
[127.0.0.1:7860/client/](http://127.0.0.1:7860/client/), and compatible Unity
clients use `/api/offer`. A remote browser requires a secure context for
microphone permission. Signaling uses TCP, and the media path uses
ICE-negotiated UDP ports. See the [Unity networking guide](UNITY_CLIENT.md)
and [Docker guide](DOCKER.md) for deployment details.

For local mode, list the available host devices first:

```sh
uv run --extra local audio_devices.py
```

Set the corresponding indexes in `audio`. Keep `--extra local` on
local-audio commands so uv retains the PortAudio dependencies.

The checked-in configuration lets you speak without a wake phrase. For a
wake-gated installation, set `wake.enabled: true` and use a configured
`wake.phrases` entry. See [audio filtering](NOISY_SPEECH.md) for server
filters and speech detection.

## Runtime behavior

- The server admits one starting or active WebRTC conversation per process.
  A competing connection receives a busy message and closes. Disconnecting
  the active client releases that session and its resources.
- The checked-in configuration leaves `runtime.webrtc_idle_timeout_secs`
  unset via a YAML null value so a muted Unity session stays connected.
  Local listening also stays available while idle.
- Whisper runs one inference at a time with two pending segments and a
  30-second continuous speech limit. Session failures and heartbeat timeouts
  appear in the logs. A failed local pipeline exits after cleanup, and a
  failed WebRTC session leaves the server available for the next client.
- Ollama requests use a 3-second connection timeout, 15-second per-I/O
  timeout, one initial retry, and a 60-second complete generation deadline.
  The default heartbeat timeout is 90 seconds.
- The conversation retains up to four player turns, 20 messages, and 4,500
  serialized characters of history. After 120 seconds of inactivity, the
  next Ollama request retains only the latest turn. The 256-token reply
  limit is separate from history and from the model's context window.
- Each Ollama request starts with the language-specific instructions and
  the four game guides. The latest Unity location and language reminder
  are attached to the outgoing player turn. This preserves a stable prompt
  prefix across scene changes when the preceding history is unchanged.
  Run `ollama ps` on the serving machine while the model is loaded to check
  its context allocation.

The optional [systemd user service](../deploy/pixelpilot.service) provides
bounded process restarts for local mode. Adjust its checkout paths and
verify local audio before installing it.

## Conversation logs

The shipped settings log finalized `USER:` transcriptions and `AGENT:`
responses at INFO with a timestamp and session ID. Interruptions are marked.
These text logs can help distinguish recognition errors from a model response
error. An interrupted transcript can omit partially played speech, so use
the physical output device to confirm audibility.

To disable conversation text, set `logging.log_conversations: false` and
restart the bot. Service metrics are collected by default and visible at
`LOG_LEVEL=DEBUG`.

## Verify

Use the [browser smoke test](../README.md#start-a-browser-session) for a
real microphone and speaker check. The runner's `/status` endpoint checks
HTTP liveness. To exercise cached speech models and a running Ollama server
without physical audio devices, run from `bot/`:

```sh
uv run verify_runtime.py --profile compact
```

The replay writes results and WAV output under `.speech-eval/`. Use
`--ollama-model MODEL` for another installed model, and
`--language en` or `--language fr` to select a voice profile.
See [language verification](LANGUAGE_ROUTING.md#verification) for WebRTC
and deterministic Ollama fixture checks.
