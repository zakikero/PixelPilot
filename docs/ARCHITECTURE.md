# PixelPilot architecture and engineering guide

PixelPilot is the Python voice backend for the Sea Wolf VR arcade. The companion Unity application renders the games, owns cabinet settings, and reports the loaded game. On the host PC, PixelPilot recognizes speech, chooses a reply or cabinet action, and synthesizes audio.

## Voice and game events

```mermaid
flowchart LR
    Client["Unity or browser"]
    subgraph Backend["PixelPilot on the host PC"]
        direction LR
        STT["Faster Whisper"] --> LLM["Ollama"] --> TTS["Kokoro"]
        Bridge["Cabinet action bridge"] --> LLM
        LLM --> Bridge
    end
    Client -->|Microphone audio| STT
    TTS -->|Spoken reply| Client
    Client <-->|Unity state and commands| Bridge
```

Pipecat runs the pipeline and handles audio through SmallWebRTC or the host microphone and speakers. WebRTC carries audio and control messages on a single connection. Cabinet actions require a compatible Unity client. Browser and host-audio modes can run the voice pipeline on their own.

Unity publishes observations of the launcher, transitions, and confirmed game scenes. A question such as “How do I aim?” can use the loaded game's guide. A question that names a different game uses the named game's guide. Scene updates identify the loaded game and its controls. The interface carries no live score, enemy, or screen data.

The action bridge correlates requests and Unity acknowledgements. For example, a music-volume change targets a separate setting from overall audio volume. A spoken language request updates the Unity setting first, then waits for confirmation that the voice pipeline has applied that language before speaking the success reply. [Unity protocol and actions](UNITY_CLIENT.md) · [Player context protocol](PLAYER_CONTEXT_IMPROVEMENT/README.md)

## Language profiles

The applied profile selects speech recognition, reply instructions, Kokoro voice, and tool messages together. French is the default.

| Language | Code | Kokoro voice |
| --- | --- | --- |
| French | `fr` | `ff_siwis` |
| English | `en` | `af_heart` |

Set the default using `--language en`, `PIXELPILOT_LANGUAGE=en`, or `language.default` in the configuration. An explicit `request_data.language` in a WebRTC offer takes precedence. During a session, a `set-language` message applies the new profile after the active turn finishes and keeps the same connection. [Language setup and tests](LANGUAGE_ROUTING.md) · [Unity runtime language protocol](UNITY_RUNTIME_LANGUAGE.md)

## Ollama context and conversation history

Each request starts with the applied language's system instructions and the guides for all four games, followed by recent conversation. PixelPilot adds the language reminder and the latest Unity location to the outgoing copy of the player's question. When Hunt is loaded, for example, “How do I aim?” travels with the game ID `sea_wolf_hunt`. The saved transcript contains the player's original words.

Placing the stable reference material first lets Ollama reuse a matching prompt prefix across scene changes. Trimming history or changing the applied language can shorten the reusable prefix.

| Setting in `bot/config.yaml` | Default | What it controls |
| --- | --- | --- |
| `history.max_user_turns` | 4 | Player turns retained, including the current turn |
| `history.max_messages` | 20 | Messages retained across those turns, including tool calls and results |
| `history.max_characters` | 4,500 | Serialized chat history before the managed system prompt and per-turn note |
| `history.idle_reset_secs` | 120 | Idle interval after which the next request keeps only the latest turn |
| `ollama.max_tokens` | 256 | Maximum generated reply length in tokens |

PixelPilot drops older complete turns to stay within the history limits. Ollama controls the model's overall context window. Run `ollama ps` on the serving PC while the model is loaded to check its allocated `CONTEXT`. Allow room for the instructions, chat history, tool schemas, turn note, and generated reply when tuning history.

## Runtime and troubleshooting

The startup path validates the shared configuration before loading models. Model names, language, wake phrases, audio devices, and cabinet actions are configured in [`bot/config.yaml`](../bot/config.yaml). Use `bot/.env` for optional secrets and environment overrides.

Run these commands from `bot/`:

| Command | Purpose |
| --- | --- |
| `uv run bot.py` | Start the default WebRTC transport with the shared configuration |
| `uv run bot.py --profile compact` | Use smaller multilingual Whisper on CPU with INT8 inference |
| `uv run --extra local audio_devices.py` | List microphone and speaker device indexes for local audio |
| `uv run --extra local bot.py -t local` | Start the host microphone and speaker transport |
| `uv run bot.py --check` | Validate settings and check that the configured Ollama model is installed |

The standard configuration selects CUDA for Whisper. The compact profile is an option for CPU testing. Set the matching device indexes before using local audio and stop the bot before switching transports. Model loading and inference readiness can be checked by running a conversation. [Full setup and hardware options](SETUP.md) · [Docker and GitLab registry publishing](DOCKER.md)

Each process admits one active or starting conversation. A second connection is closed before model allocation. The shared WebRTC profile keeps the session available through muted gameplay. Conversation logs record timestamped `USER:` transcripts and `AGENT:` responses, with session IDs and interruption markers. Restart the bot after checking out updates. [Logging and opt-out](SETUP.md#conversation-logs)

### Code map

| Source | Responsibility |
| --- | --- |
| [`cli.py`](../bot/pixelpilot/cli.py) | Configuration, startup, and transport selection |
| [`voice_pipeline.py`](../bot/pixelpilot/voice_pipeline.py) | Shared conversation pipeline |
| [`arcade_tools.py`](../bot/pixelpilot/arcade_tools.py) | Voice commands and acknowledged cabinet actions |
| [`player_context.py`](../bot/pixelpilot/player_context.py) and [`session_prompt.py`](../bot/pixelpilot/session_prompt.py) | Scene snapshots and per-request prompt context |
| [`language_control.py`](../bot/pixelpilot/language_control.py) and [`history.py`](../bot/pixelpilot/history.py) | Turn-boundary language changes and history limits |

## Verification

Run from `bot/` after `uv sync --locked --python 3.12`:

```bash
uv run python -m unittest discover -s tests -v
uv run --no-sync ruff check .
uv run --no-sync ruff format --check .
```

For optional audio checks and Pyright, install the extra dependencies with `uv sync --locked --python 3.12 --extra local --extra isolation`. Then run `uv run --no-sync python -m unittest discover -s tests -v` and `uv run --no-sync pyright`. See the setup guide for PortAudio requirements.

The live WebRTC verifier exercises scene updates and language switching with a simulated cabinet, an Ollama fixture, and real synthesized return audio. For a cabinet acceptance check, connect a compatible Unity build, hold the right controller grip while speaking, and compare game launches and volume changes with the resulting cabinet state. [Verification instructions](PLAYER_CONTEXT_IMPROVEMENT/README.md#verify) · [Verifier source](../bot/verify_player_context.py)

## Further reading

- [Sea Wolf developer guide (French)](../GUIDE_DEVELOPPEUR.md)
- [Windows installation guide (French)](../GUIDE_INSTALLATION_PIXELPILOT.md)
- [Speech in noisy rooms and voice isolation](NOISY_SPEECH.md)
