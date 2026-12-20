# PixelPilot 🎙️

<div align="center">

![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![Pipecat 1.12.0](https://img.shields.io/badge/Pipecat-1.12.0-4C6EF5)
![Ollama local models](https://img.shields.io/badge/Ollama-Local%20LLM-111827?logo=ollama&logoColor=white)
![NVIDIA CUDA 12](https://img.shields.io/badge/NVIDIA-CUDA%2012-76B900?logo=nvidia&logoColor=white)

**An embedded AI voice agent powered by local models.**

[Features](#-key-features) · [Architecture](#-architecture) · [Tech stack](#-tech-stack) · [Quick run](#-quick-run)

</div>

## 🚀 Snapshot

- **Turn speech into a reply** by running the full voice stack on the host PC.
- **Deploy on Windows or Linux** with NVIDIA acceleration or a compact CPU profile for speech recognition.
- **Embed the agent in a product** through a WebRTC connection that carries audio and application events.

## 🧩 Key features

- **Streaming spoken replies** with support for interruptions.
- **English and French voice profiles** that switch recognition, reply language, and synthesis voice between turns in the same session.
- **Two audio transports** for WebRTC clients and direct microphone and speaker access through PortAudio.
- **Context-aware actions** that use state from a connected application and confirm the result after its acknowledgement.

## 🏗️ Architecture

```mermaid
flowchart LR
    Mic["Microphone"] --> STT["Faster Whisper<br/>Speech recognition"]
    STT --> LLM["Llama 3.2 3B<br/>Ollama"]
    LLM --> TTS["Kokoro<br/>Speech synthesis"]
    TTS --> Reply["Spoken reply"]
```

Pipecat manages turns and connects the models. The Sea Wolf Unity app uses the RTVI data channel to send state and receive voice commands. [Engineering guide](docs/ARCHITECTURE.md) · [Unity integration](docs/UNITY_CLIENT.md)

## 🛠️ Tech stack

| Layer | Technologies |
| --- | --- |
| Voice pipeline | Python, Pipecat, Silero VAD |
| Speech recognition | Faster Whisper, CTranslate2 |
| Response generation | Ollama, Llama 3.2 3B |
| Speech synthesis | Kokoro |
| GPU runtime | NVIDIA CUDA 12, cuBLAS, cuDNN 9 |
| Audio and application transport | SmallWebRTC, RTVI, PortAudio |

## 💼 What this demonstrates

- **Running AI on local hardware.** The locked Python environment supplies the CUDA libraries for Windows x64 and Linux x86-64. PixelPilot registers the NVIDIA DLL paths on Windows and loads the shared libraries on Linux.
- **Keeping the voice pipeline responsive.** Whisper decodes off the async event loop. Inference queues, generation deadlines, and conversation history have explicit limits.
- **Designing a client protocol.** Capability negotiation and versioned state updates keep the agent aligned with a connected application as its state changes.

Zakaria Kerouani built the initial voice backend and implemented runtime language switching and scene-aware responses as part of the Sea Wolf team. [Pipeline verification and replay](docs/ARCHITECTURE.md#verify-a-local-run)

## ⚡ Quick run

### Review without installing

Start with the [architecture walkthrough](docs/ARCHITECTURE.md) to see how a spoken turn travels through the pipeline. The [Unity integration guide](docs/UNITY_CLIENT.md) shows how the app shares context and acknowledges voice actions.

### Run the unit tests without downloading models

With **Python 3.12** and **uv**, run these commands from the repository root. The unit suite doesn't require Ollama, a microphone, or model weights. Tests for optional features may be skipped in the default environment.

```bash
cd bot
uv sync --locked --python 3.12
uv run --no-sync python -m unittest discover -s tests -v
```

The locked install still includes NVIDIA runtime wheels on supported Linux and Windows systems, even if you only run the tests or use CPU speech recognition. Allow time and disk space for the dependency download.

### Start a browser session

Use the locked environment above. Install **Ollama** and make sure it is running (start `ollama serve` in a separate terminal if needed). From `bot/`, pull the configured model, check that PixelPilot can see it, then start the server:

```bash
ollama pull llama3.2:3b
uv run --no-sync bot.py --profile compact --language en --check
uv run --no-sync bot.py --profile compact --language en --host 127.0.0.1
```

Open the [browser client](http://127.0.0.1:7860/client/), connect, allow microphone access, and ask **“What can you help me with?”** The compact profile runs Whisper on CPU; Ollama manages its own device choice. The first conversation can download Whisper and Kokoro weights.

### Run with NVIDIA CUDA

Check that `nvidia-smi` detects the GPU, then launch the standard profile for `large-v3-turbo` on CUDA with INT8.

```bash
uv run bot.py --profile standard --language en --host 127.0.0.1
```

[Native GPU setup](docs/ARCHITECTURE.md#native-nvidia-deployment) · [Windows install guide (French)](GUIDE_INSTALLATION_PIXELPILOT.md) · [Host audio](docs/SETUP.md#start-a-transport) · [Docker](docs/DOCKER.md)

## License

[Apache 2.0](LICENSE)
