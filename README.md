# PixelPilot

**An embedded AI voice agent powered by local models.**

PixelPilot turns microphone audio into spoken replies on a host PC. Built in Python with Pipecat, it combines Faster Whisper for speech recognition, Llama 3.2 3B through Ollama for responses, and Kokoro for speech synthesis. Try the agent through a browser or connect it to an application over WebRTC.

[Run locally](#run-locally) · [Configure NVIDIA acceleration](docs/ARCHITECTURE.md#native-nvidia-deployment) · [Explore the architecture](docs/ARCHITECTURE.md)

```mermaid
flowchart LR
    Voice["Microphone"] --> STT["Faster Whisper<br/>Speech recognition"]
    STT --> LLM["Llama 3.2 3B<br/>Ollama"]
    LLM --> TTS["Kokoro<br/>Speech synthesis"]
    TTS --> Reply["Spoken reply"]
```

## Engineering highlights

- **Native GPU inference.** The standard profile runs `large-v3-turbo` on NVIDIA CUDA using CTranslate2 with INT8. The locked environment installs CUDA 12 cuBLAS and cuDNN 9 on Windows x64 and Linux x86-64. PixelPilot registers or loads those libraries at startup.
- **Bounded inference.** Whisper decodes on a worker thread with a bounded queue. Ollama requests have deadlines, and conversation history has a fixed budget.
- **English and French voice profiles.** Switch speech recognition, reply language, and voice between turns within the same session.
- **Application tool calls.** Compatible clients can send live application context and acknowledge actions over the WebRTC data channel. The agent can use that feedback to confirm the result aloud.

Zakaria Kerouani built the initial voice backend and implemented runtime language switching and scene-aware responses as part of the Sea Wolf team.

## Run locally

Install **Python 3.12**, **uv**, and **Ollama**. Start Ollama with `ollama serve` in a separate terminal if it is stopped. Then run these commands from the repository root.

```bash
cd bot
uv sync --locked --python 3.12
ollama pull llama3.2:3b
```

### Start a browser session

Use the compact Whisper profile to try the agent with CPU speech recognition.

```bash
uv run bot.py --profile compact --language en --host 127.0.0.1
```

Open the [browser client](http://127.0.0.1:7860/client/), connect, and allow microphone access. Try **“What can you help me with?”** The first conversation can download the speech models.

### Run with NVIDIA CUDA

With a compatible NVIDIA driver installed, check that `nvidia-smi` sees the GPU. Start the standard profile to run Whisper on CUDA.

```bash
uv run bot.py --profile standard --language en --host 127.0.0.1
```

The optional PortAudio transport uses the host microphone and speakers directly. [Host audio setup](docs/SETUP.md#start-a-transport) · [Native Windows setup (French)](GUIDE_INSTALLATION_PIXELPILOT.md) · [Docker deployment](docs/DOCKER.md)

## Example integration

The Sea Wolf Unity app is a client of PixelPilot. It sends application state to the agent and receives voice commands over the same connection as the audio. This repository contains the Python agent and its client protocol. [Unity integration guide](docs/UNITY_CLIENT.md)

## License

[Apache 2.0](LICENSE)
