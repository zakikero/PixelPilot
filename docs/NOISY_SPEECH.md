# Audio filtering and noisy rooms

PixelPilot applies at most one server input filter before Silero voice
activity detection and Whisper recognition. Browser capture processing
can run before that filter.

| `audio.input_filter` | Behavior |
| --- | --- |
| `auto` | Uses browser processing for WebRTC and RNNoise for local audio when `audio.noise_reduction` is enabled. |
| `none` | Bypasses server filtering. |
| `rnnoise` | Suppresses background noise. Install the `denoise` extra for WebRTC or the `local` extra for host audio. |
| `voxlock` | Isolates a speaker using a clean reference sample. Install the `isolation` extra. |

In the shipped [configuration](../bot/config.yaml), VAD starts after 0.2
seconds of speech and waits for 0.8 seconds of silence. VAD thresholds and
the optional wake phrase detect speech and timing. Speaker selection needs
a reference sample or microphone placement that favors the player.

## Enable RNNoise

Set `audio.input_filter: rnnoise` and run from `bot/`:

```sh
uv run --extra denoise bot.py --profile compact
uv run --extra local bot.py -t local --profile compact
```

Use the command for the desired transport. Startup reports if the requested
filter cannot initialize.

## Enable reference-speaker isolation

Save 3–30 seconds of clean speech from the current player. Change these
fields in the existing `audio` section:

```yaml
audio:
  input_filter: voxlock
  speaker_sample: .voice-samples/current-player.wav
  isolation_chunk_ms: 80
  isolation_threads: 2
```

Relative sample and model paths resolve against `bot/`.
`.voice-samples/` is ignored by Git. Before a cabinet test, cache the
VoxLock weights and then start the chosen transport:

```sh
uv run --extra isolation python -c "import voxlock; voxlock.VoxLock(precision='int8', threads=2)"
uv run --extra isolation bot.py --profile compact
```

For host audio, use
`uv run --extra local --extra isolation bot.py -t local --profile compact`.
`audio.isolation_model_dir` can point to an offline directory containing
compatible `enroll.onnx` and `chunk_int8.onnx` weights.

Use a fresh reference when the player changes and reconnect for the new
configuration to take effect. A fixed reference can suppress another
player, so keep reference-speaker isolation off during walk-up testing
unless a clean sample is available for each player.

## Verify in the target room

Place the microphone near the playing position and away from the cabinet
speakers when possible. Compare the same phrases with and without server
filtering. Include both languages, all four game names, quiet speech,
overlapping voices, and game sound. Record recognition errors, false
activations, missed speech, and time to the first spoken response.

For a controlled software comparison, run from `bot/`:

```sh
uv run --extra isolation verify_noisy_speech.py
```

The script synthesizes a French target and an English interferer, mixes
them, then transcribes the clean, mixed, and isolated samples with
Whisper `base`. Artifacts are written to `.speech-eval/`. Once model
weights are cached, set `HF_HUB_OFFLINE=1` for offline runs. The
[recorded synthetic run](evidence/noisy-speech-synthetic-2026-10-27.json)
had 19 word errors on the mixture and two after isolation. It uses
synthetic voices without a room, crowd, or physical microphone, so
evaluate target-room performance with the cabinet checklist above.
