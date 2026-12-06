# PixelPilot

**A local AI voice host for the Sea Wolf VR arcade.**

Players can launch a game, ask how to play, and adjust settings by speaking in English or French. PixelPilot runs the voice assistant on a nearby PC while the headset renders the game.

[See what players can say](#what-players-can-say) · [Try it in your browser](#try-it-in-your-browser) · [Explore the architecture](docs/ARCHITECTURE.md)

![Sea Wolf Hunt gameplay in Unity, with an underwater scene and a circular aiming reticle](docs/assets/sea-wolf-hunt.png)

*Sea Wolf Hunt, one of four modes in the companion Unity project.*

## What players can say

| Say | What happens in the arcade |
| --- | --- |
| “Launch Sea Wolf Hunt.” | Unity opens Hunt from the launcher. |
| “How do I aim?” | PixelPilot explains the controls for the game Unity reports as loaded. |
| “Turn the music down.” | Unity lowers the music through its dedicated volume control. |
| “Parle français.” | The cabinet updates its language preference and PixelPilot switches its recognition, replies, and voice. |

## How it works

- **One connection for voice and game events.** Unity streams microphone audio to the Python backend over WebRTC. The same connection carries spoken replies, game state, and commands.
- **The game supplies the context.** Unity reports when a scene has finished loading. PixelPilot uses that state to answer questions about the right game and waits for Unity’s acknowledgement before confirming an action.
- **Speech and AI run locally.** Pipecat connects Faster Whisper for speech recognition, Ollama for language-model inference, and Kokoro for spoken replies.

Zakaria Kerouani built the initial voice backend and implemented runtime language switching and scene-aware guidance as part of the Sea Wolf team.

A live WebRTC test verified scene updates and synthesized replies in both languages using a simulated cabinet and a model fixture. [WebRTC verification instructions](docs/PLAYER_CONTEXT_IMPROVEMENT/README.md#verify)

## Try it in your browser

Install **Python 3.12**, **uv**, and **Ollama**. Start Ollama with `ollama serve` in a separate terminal if it is stopped. From the repository root, install the dependencies, download the model, and start PixelPilot.

```bash
cd bot
uv sync --locked --python 3.12
ollama pull llama3.2:3b
uv run bot.py --profile compact --language en --host 127.0.0.1
```

Open the [local browser client](http://127.0.0.1:7860/client/), connect, and allow microphone access. Try **“What games can I play?”** The first session may download the speech models. The browser demo supports conversation. Game launches and cabinet settings require the companion Unity client.

[Full setup and troubleshooting](docs/SETUP.md) · [Unity integration](docs/UNITY_CLIENT.md) · [Docker deployment](docs/DOCKER.md)

## License

[Apache 2.0](LICENSE)
