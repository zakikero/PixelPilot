# PixelPilot beta

PixelPilot is a local voice assistant for the SeaWolf arcade cabinet. The
Pipecat pipeline uses Whisper for speech recognition, Ollama for responses,
and Kokoro for speech synthesis. Test it in a browser over SmallWebRTC, from
the host's audio devices, or with a compatible SeaWolf Unity client.

## Start a browser session

Install Python 3.11–3.13, [uv](https://docs.astral.sh/uv/), and
[Ollama](https://ollama.com/download). If Ollama is not already running, start
it in a separate terminal with `ollama serve`. From the repository root:

```sh
cd bot
uv sync --locked --python 3.12
ollama pull llama3.2:3b
uv run bot.py --profile compact --check
uv run bot.py --profile compact --host 127.0.0.1
```

The compact profile runs multilingual Whisper `base` on CPU. The standard
profile uses the checked-in Whisper `large-v3-turbo` CUDA configuration.
The first conversation can download Whisper and Kokoro weights. The
`--check` command validates the settings and checks the Ollama model
inventory. Connect and speak to verify recognition and synthesis.

Open [the browser client](http://127.0.0.1:7860/client/), connect, and allow
microphone access. With the default French profile, try “Comment viser dans
Sea Wolf Hunt ?” You should hear an answer in French about controller aiming.
Restart the bot with `--language en` and try “How do I aim in Sea Wolf Hunt?”
to check English. Disconnect and reconnect once to check that a fresh
conversation starts. The backend admits one starting or active session at a
time.

The terminal logs recognized `USER:` text and completed `AGENT:` replies at
INFO. When reporting a beta issue, include the transport, inference profile,
selected language, and the relevant session ID and log lines. See the
[setup guide](docs/SETUP.md#conversation-logs) for what these logs capture
and how to disable them.

## Test with the cabinet

To test the native Unity client, disconnect the browser and follow the
[same-computer or Quest LAN setup](docs/UNITY_CLIENT.md). Hold the right
controller grip while speaking and release to submit the turn. Verify these
behaviors on a compatible build:

- Ask for the controls once a game opens, then return to the launcher and
  ask where you are. Replies use the location published by Unity.
- Try launching a game and changing the cabinet volume and music volume.
  Check the actual cabinet state against the spoken result.
- Change languages in the settings and try a spoken request such as “Speak
  English.” Check the saved cabinet setting and the next spoken response.

## Configuration and deployment

[bot/config.yaml](bot/config.yaml) defines the models, French and English
profiles, audio, wake phrase, and cabinet features. The wake phrase is
disabled in the shipped configuration. See the [setup guide](docs/SETUP.md)
for custom configurations, CUDA, and host microphone/speaker setup.

- [Docker deployment](docs/DOCKER.md) covers building from the beta checkout,
  model caches, and WebRTC networking.
- [English and French voice sessions](docs/LANGUAGE_ROUTING.md) covers
  language selection and standalone speech checks.
- [Unity runtime language](docs/UNITY_RUNTIME_LANGUAGE.md) and
  [player context](docs/PLAYER_CONTEXT_IMPROVEMENT/README.md) document the cabinet protocol.
- [Audio filtering](docs/NOISY_SPEECH.md) covers RNNoise, optional speaker
  isolation, and testing in arcade noise.

## Developer checks

Run from `bot/` after `uv sync --locked --python 3.12`:

```sh
uv run --no-sync ruff check .
uv run --no-sync ruff format --check .
uv run --no-sync python -m unittest discover -s tests -v
```

Install `uv sync --locked --python 3.12 --extra local --extra isolation` to include
optional audio tests, then repeat the tests and run
`uv run --no-sync pyright`. See the [setup guide](docs/SETUP.md) for
PortAudio prerequisites and live diagnostics.
