# English and French voice sessions

One language profile controls Whisper recognition, the Ollama response
instructions, Kokoro synthesis, tool descriptions, and fixed confirmations.

| Code | Recognition | Kokoro voice | Synthesis language |
| --- | --- | --- | --- |
| `fr` | French | `ff_siwis` | `fr-FR` |
| `en` | English | `af_heart` | `en-US` |

## Select a startup language

The shipped configuration starts in French. From `bot/`:

```sh
uv run bot.py --profile compact --language en
uv run bot.py --profile compact --language fr
uv run --extra local bot.py -t local --profile compact --language en
```

For WebRTC, a client can include `"request_data": {"language": "en"}` in
its `POST /api/offer` body. The precedence is the client's explicit
language, then `--language`, then `PIXELPILOT_LANGUAGE`, then
`language.default`. Use the exact codes `en` and `fr`. Omitting the field
uses the server default. Invalid explicit values close the peer and log the
configuration error before loading models.

Set voices and optional Whisper spelling hints under `language.profiles`
in [bot/config.yaml](../bot/config.yaml). For older custom YAML, move
`whisper.language`, `whisper.initial_prompt`, `kokoro.voice`, and
`kokoro.language` into the corresponding language default and profile
settings. A null `stt_initial_prompt` disables the hint. Whisper model,
device, and compute settings are shared by both languages.

## Change languages during a session

The Unity cabinet setting is authoritative. The client requests a new
profile using `set-language` on the existing WebRTC connection. PixelPilot
pauses new microphone turns, drains the current turn, updates the profile,
then acknowledges the result. `get-language` reports the applied and
pending state. See the [runtime language protocol](UNITY_RUNTIME_LANGUAGE.md).

On a client that supports spoken language changes, an explicit request such
as “Speak English” updates the same cabinet setting before the profile is
applied and a final confirmation is spoken. See the
[player context and voice action protocol](PLAYER_CONTEXT_IMPROVEMENT/README.md).

The Ollama request repeats the applied language beside the latest player
question. This reminder leaves transcript text and tool results intact.
Whisper may misrecognize an utterance spoken in a different language from
the active profile. Test the deployed recognizer and Ollama model with human
speakers in both languages.

## Verification

Run from `bot/` with Ollama and the configured model available. These
in-memory tests exercise real recognition and synthesis and save WAV and JSON
output under `.speech-eval/`:

```sh
uv run verify_runtime.py --profile compact --language en
uv run verify_runtime.py --profile compact --language fr
```

Start the bot separately to exercise real WebRTC. Run these sequentially so
each test has the single conversation slot:

```sh
uv run verify_webrtc_language.py --language en
uv run verify_webrtc_language.py --language fr
uv run verify_runtime_language.py --languages en fr en
```

The first two clients send the initial offer flag and exercise audio in both
directions. `verify_webrtc_language.py --input-wav PATH` replays a mono
16-bit PCM WAV at 16 kHz. The third client submits language changes while
the prior reply is playing on the same connection. Pass `--endpoint URL`
to test a different offer address.

For a deterministic in-memory check, run
`uv run tests/fixtures/ollama_stub.py` in a separate terminal, set
`OLLAMA_BASE_URL=http://127.0.0.1:17861/v1`, then run:

```sh
uv run verify_runtime.py --profile compact --ollama-model fixture --language en
uv run verify_runtime.py --profile compact --ollama-model fixture --language fr
```

For WebRTC fixture checks, start the bot with a copy of the YAML using
`ollama.model: fixture` and the fixture host. These checks exercise the
language and media pipeline with fixed replies. Use the deployed Ollama
model, a physical microphone and speakers, and the headset for beta
acceptance of model responses and audio.
