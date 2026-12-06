# PixelPilot architecture and local deployment

PixelPilot is a Pipecat voice agent that runs on a host PC. Python handles speech recognition, speech synthesis, turn management, and the application protocol. A local Ollama process serves the chat model at `http://localhost:11434/v1` by default.

## Inference pipeline

| Stage | Component | Responsibility |
| --- | --- | --- |
| Voice activity | Silero VAD | Detects speech boundaries in incoming audio |
| Speech recognition | Faster Whisper with CTranslate2 | Transcribes the current turn in the applied language |
| Response generation | Ollama with `llama3.2:3b` | Streams a response using system instructions, recent messages, and available context |
| Speech synthesis | Kokoro | Converts response text to audio with the selected English or French voice |

Pipecat uses the same inference pipeline for SmallWebRTC and host microphone/speaker audio. WebRTC carries audio alongside an RTVI data channel for client messages. The optional local-audio transport uses PortAudio and the configured input and output device indexes. [Pipeline source](../bot/pixelpilot/voice_pipeline.py) · [Transport setup](SETUP.md#start-a-transport)

## Native NVIDIA deployment

| Whisper profile | Model | Device |
| --- | --- | --- |
| Standard | `large-v3-turbo` | NVIDIA CUDA with INT8 |
| Compact | Multilingual `base` | CPU with INT8 |

On Windows x64 and Linux x86-64, `uv sync --locked --python 3.12` installs the pinned `nvidia-cublas-cu12` and `nvidia-cudnn-cu12` wheels into the Python environment. The host supplies the compatible NVIDIA driver. PixelPilot sets up the library loader before creating the CUDA recognition service.

- **Native Windows.** PixelPilot finds the wheels' `bin` directories, registers them with `os.add_dll_directory`, and adds them to the current process's `PATH` so cuDNN can load its component DLLs.
- **Linux.** PixelPilot loads the wheels' shared libraries with `RTLD_GLOBAL` so CTranslate2 can resolve cuBLAS and cuDNN when inference starts.

The profile controls Whisper. Ollama manages its own CPU and GPU placement. Use `nvidia-smi` to check the host driver, and run `ollama ps` after a real conversation loads the model to inspect its processor and context allocation. The first conversation can download Whisper and Kokoro weights. [CUDA loader source](../bot/pixelpilot/cuda_libraries.py) · [Pinned dependencies](../bot/uv.lock) · [Native Windows install guide (French)](../GUIDE_INSTALLATION_PIXELPILOT.md)

## Runtime behavior

- **Speech processing.** The Whisper adapter runs decoding and consumes its lazy segment iterator on a dedicated worker thread. The default configuration allows one active decode and two queued segments, with a 30-second limit per continuous speech segment.
- **Generation.** Ollama uses bounded connection and read timeouts, one initial retry, and a 60-second deadline for a streamed reply. The configured output cap is 256 tokens. A fixed system-prompt prefix precedes the bounded history and the current turn's context, which can help Ollama reuse cached prompt work.
- **Session lifecycle.** Each process admits one starting or active WebRTC session at a time. A second client receives a busy response, and disconnects release the active session's resources. Conversation logs record finalized transcripts and replies with timestamps and session IDs. [Service implementations](../bot/pixelpilot/services.py) · [Runtime configuration](../bot/config.yaml) · [Logging and opt-out](SETUP.md#conversation-logs)

### Conversation history

| Setting | Default | Scope |
| --- | --- | --- |
| `history.max_user_turns` | 4 | Retained player turns, including the current turn |
| `history.max_messages` | 20 | Messages across those turns, including tool calls and results |
| `history.max_characters` | 4,500 | Serialized history before the managed instructions and per-turn context |
| `history.idle_reset_secs` | 120 | Idle time after which the next request keeps only the latest turn |

The history manager removes older complete turns to preserve message and tool-call order. The model's overall context window also includes system instructions, tool schemas, and generated text. [History source](../bot/pixelpilot/history.py) · [Prompt assembly](../bot/pixelpilot/session_prompt.py)

### Language profiles

French (`fr`, Kokoro `ff_siwis`) is the shipped default. English (`en`, Kokoro `af_heart`) can be selected with `--language en`, `PIXELPILOT_LANGUAGE=en`, or `language.default` in the configuration. An explicit `request_data.language` in a WebRTC offer takes precedence. A `set-language` message applies changes to recognition, response instructions, speech synthesis, and tool messages after the current turn finishes. [Language configuration](LANGUAGE_ROUTING.md) · [Runtime language protocol](UNITY_RUNTIME_LANGUAGE.md)

## Client integration

A compatible application can send state snapshots and receive structured actions on the WebRTC data channel. The bridge correlates requests with client acknowledgements. The agent can use the latest confirmed state when generating a reply or deciding whether to report an action as complete.

The Sea Wolf Unity client uses this interface to tell the agent which game is loaded and to apply requests such as starting a game, adjusting volume, or switching language. The speech pipeline also runs with a browser or the host's own audio devices. [Client integration guide](UNITY_CLIENT.md) · [State and tool protocol](PLAYER_CONTEXT_IMPROVEMENT/README.md) · [Action bridge source](../bot/pixelpilot/arcade_tools.py)

## Verify a local run

Run these commands from `bot/` after installing the locked dependencies and starting Ollama.

```bash
uv run bot.py --check
uv run verify_runtime.py --profile compact
uv run --no-sync python -m unittest discover -s tests -v
```

The config check verifies that the configured model is available in Ollama. The runtime verifier replays speech through the pipeline and writes a WAV file and diagnostics. A separate WebRTC verifier exercises context updates and language switching with simulated cabinet actions. Confirm a physical microphone and speaker with the browser smoke test. [Runtime verifier](../bot/verify_runtime.py) · [WebRTC verifier](PLAYER_CONTEXT_IMPROVEMENT/README.md#verify) · [Browser smoke test](../README.md#start-a-browser-session)
