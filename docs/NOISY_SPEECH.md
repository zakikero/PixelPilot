# Speech recognition in a room with other people talking

Review and implementation: **2026-10-27**, on
`optimize/pipecat-efficiency-resilience`, after revision `228928c`.
Runtime: Pipecat **1.12.0**, Python **3.12.3**, WSL2.

The cabinet or laptop microphone will be **at least about one metre from the
player**. That makes microphone placement and selecting the intended speaker
more important than merely increasing the speech detector's threshold.
This change adds optional local speaker isolation, configurable speech
detection, failure handling, and a repeatable two-speaker diagnostic.

In the controlled synthetic example, Whisper made **19 word errors with two
voices mixed together and 2 after isolation**. This establishes that the backend
works on that example. It does not establish accuracy at the cabinet: no real
microphone, room reverberation, crowd, or game loudspeaker was involved.

## What will make the largest practical difference

Move the microphone toward the player's normal speaking position if the cabinet
allows it. A short gooseneck near the controls is a practical candidate to test
at roughly 20–40 cm. That range is a proposed experiment, not a guaranteed
specification. Aim it toward the player's mouth and away from the cabinet's
loudspeakers. Increasing gain also increases the captured background sound;
it does not recover the original speech-to-noise ratio. Shure's
[microphone placement guidance](https://service.shure.com/articles/en_US/Knowledge/critical-distance-and-microphone-placement)
explains the importance of distance and reflected sound.

If a metre or more is unavoidable, evaluate a directional microphone or an
array with beamforming aimed at the player's position. It must be tested with
people talking beside and behind the player. Beamforming can reject sound from
other angles, but cannot repair every room or separate people standing in the
same direction. See [Axis's microphone pickup white paper](https://whitepapers.axis.com/en-us/microphone-pickup-range)
and [DPA's placement and intelligibility guidance](https://www.dpamicrophones.com/mic-university/background-knowledge/facts-about-speech-intelligibility/).
Avoid blocking the microphone inside the cabinet; reduce nearby fan noise and
strong reflections where practical.

For a cabinet used by changing visitors, good capture hardware and a deliberate
“talk to the assistant” interaction should come first. A button can reduce
unintended activation, but it cannot remove a voice overlapping the player's
words. A cabinet button or automatic per-player enrollment interface is **not
implemented in this change**.

## What was already present

The installed prebuilt SmallWebRTC client already requests mono capture,
`echoCancellation: true`, and `noiseSuppression: true`. These are browser
constraints; actual device and browser behavior still need checking. The
original local mode already used RNNoise when `audio.noise_reduction` was true.

[RNNoise](https://docs.pipecat.ai/api-reference/server/services/audio-filters/rnnoise-filter)
reduces background noise locally. It is useful for testing fan and room noise,
but its interface has no reference voice identifying which person to retain.
Silero likewise detects speech; it does not identify the player. Raising its
confidence or volume threshold can discard a quiet, distant player while
still accepting a louder bystander. Its documented parameters are described in
[Pipecat's Silero reference](https://docs.pipecat.ai/api-reference/server/services/vad/silero-vad-analyzer).

The existing wake phrase also is not a speaker identifier. Another person can
say it. Language-model prompting happens after recognition and cannot restore
words already lost or mixed with another conversation.

## Implemented audio path

```mermaid
flowchart LR
    A[Microphone and capture processing] --> B[Selected optional input filter]
    B --> C[Single Silero VAD]
    C --> D[Threaded Whisper]
    D --> E[Wake phrase and turn handling]
    E --> F[Ollama and Kokoro]
```

Both WebRTC and local mode now use the same selection factory in
[audio_filters.py](../bot/pixelpilot/audio_filters.py). Filters run before speech detection
and transcription, so a suppressed bystander need not trigger downstream work.

| `audio.input_filter` | Behavior |
| --- | --- |
| `auto` | Default: browser capture processing for WebRTC; existing RNNoise selection for local mode. |
| `none` | No server input filter. Browser capture processing remains browser controlled. |
| `rnnoise` | Explicit RNNoise on either transport; optional `denoise` or `local` extra. |
| `voxlock` | Isolate the speaker in an explicitly supplied clean reference recording; optional `isolation` extra. |

The server chooses one filter. Installing an extra alone does not enable it.
Browser processing may still precede the selected server filter; compare
recordings before deciding whether stacking processing helps.

### Optional reference-speaker isolation

[Pipecat documents VoxLock](https://docs.pipecat.ai/api-reference/server/services/audio-filters/voxlock)
as a community integration tested against Pipecat 1.12.0; Pipecat does not
officially test or support it. It uses local CPU inference without an API key
after the model download. Our optional dependency is pinned to **VoxLock 1.2.0**.

The adapter uses its public core API rather than the upstream automatic
enrollment wrapper. It requires **3–30 seconds of clean speech from the current
player**, rejects silent or invalid samples, and never selects a voice from an
uncontrolled crowd recording. The model uses three seconds from that sample.
Record the reference without other people or the assistant talking.

This is a manual reference-file backend. When the player changes, supply the
new player's reference and reconnect/restart the session. Reusing someone
else's reference can suppress the new player. There is no completed enrollment
screen or automatic player-change detector. Do not enable this mode for
arbitrary visitors with one permanent reference file.

Defaults are INT8 inference, **two inference threads**, and **80 ms chunks**.
There is chunk buffering, inference time, resampling delay, and the model's
roughly 24 ms streaming lookahead. Total end-to-end latency is not just 80 ms.
See the [model implementation](https://github.com/arbazsiddiqui/voxlock) for the
streaming API. Reference loading, enrollment, resampling, and inference run on
one owned worker thread instead of blocking the async event loop.

The two downloaded ONNX files total **77,584,388 bytes, about 74 MiB** on this
machine. This is a separate model cache, not a measured RAM requirement.
VoxLock 1.2.0 selects model revision
`2413b292bc2c337bfc19a9802aaf3e011e68e9c4`; explicit offline model folders must
contain the compatible `enroll.onnx` and `chunk_int8.onnx` files from `onnx/v2`.
The lock file adds one optional package; its core dependencies already exist
in this pipeline. Default browser installation does not acquire the isolation
package or download its weights.

### Failure handling and settings

An explicitly selected RNNoise filter now fails visibly if its native engine
cannot initialize. Runtime filter errors produce a permanent pipeline error
instead of silently killing the microphone task while heartbeats continue.
The session then follows the existing cancellation and failure reporting path.

VoxLock cleanup joins native work before releasing the model and speaker state,
including cancellation during setup or inference. Each session owns its stream.
Disabling and re-enabling the filter clears old streaming and resampler state.
Native calls cannot be forcibly cancelled; a permanently stuck native call
still needs process supervision.

The new `vad` section exposes validated confidence, minimum volume, start time,
and stop time. Defaults remain **0.7 / 0.6 / 0.2 s / 0.2 s**. Tune only after
listening to captures: quiet player speech must still pass. Increasing
`stop_secs` may tolerate pauses but adds delay. VAD tuning cannot replace
speaker selection.

## Enable and compare

Run commands from `bot/`. Save a real player's clean reference, for example at
`.voice-samples/current-player.wav`. That directory is ignored by Git.
Edit these fields in the existing `audio` section of `config.yaml`:

```yaml
audio:
  input_filter: voxlock
  speaker_sample: .voice-samples/current-player.wav
  isolation_chunk_ms: 80
  isolation_threads: 2
```

Keep the other existing audio fields. Relative sample and model paths resolve
against `bot/`, including when using a configuration stored elsewhere.

```bash
# Browser microphone
uv run --extra isolation bot.py

# Host microphone
uv run --extra local --extra isolation bot.py -t local
```

Preload the optional weights before a cabinet session, so a download does not
consume the setup deadline:

```bash
uv run --extra isolation python -c "import voxlock; voxlock.VoxLock(precision='int8', threads=2)"
```

For RNNoise alone, select `input_filter: rnnoise` and run
`uv run --extra denoise bot.py` for WebRTC, or use the `local` extra for host
audio. Return to `input_filter: auto` to restore the default selection.
These modes use no new paid service or API key.
[Krisp VIVA](https://docs.pipecat.ai/api-reference/server/services/audio-filters/krisp-viva-filter)
is another Pipecat voice-isolation option, but requires its SDK/model and
license setup. It was not installed or integrated here.

## Controlled speech test and its limits

[verify_noisy_speech.py](../bot/verify_noisy_speech.py) synthesizes a French
target voice and a different English voice with cached Kokoro, mixes them at
equal RMS over the complete clip, applies the real isolation model, then
transcribes clean, mixed, and isolated versions using CPU INT8 Whisper `base`
with two CPU threads and French forced for all three comparisons. The target
is padded with one second of silence on either side. This diagnostic does not
change the application's automatic language selection or standard Whisper
model. It does not run wake detection, Ollama, or a complete conversation.

The scripted target contains 18 words, including “Sea Wolf Reborn.” The
2026-10-27 run produced the following
[saved result and transcripts](evidence/noisy-speech-synthetic-2026-10-27.json):

| Input to Whisper | Word errors | Word error rate |
| --- | ---: | ---: |
| Clean target | 4 / 18 | 22.2% |
| Two voices mixed | 19 / 18 | 105.6% |
| Same mixture after isolation | 2 / 18 | 11.1% |

Word error rate counts insertions, deletions, and substitutions after lowercasing
and splitting word tokens. It can exceed 100% when recognition inserts words.
The clean and isolated transcripts still misrecognize the game name. Their
different spellings/tokenization partly explain why the isolated score is
lower; this does **not** show isolation generally beats clean speech. Game-name
accuracy needs its own evaluation. The existing `whisper.hotwords` setting can
be tested with the actual catalog, with checks for false recognitions too.

The reference was **5.184 s**, the mixture **9.232 s**, and padded streaming
input **9.740 s**. Cached model start took **0.279 s**. Filtering took **4.720 s**,
a real-time factor of **0.485**. This was an isolated filter measurement;
Whisper and TTS were not doing inference concurrently. It does not guarantee
real-time operation when all services share a slower cabinet CPU. Total process
RSS, sustained concurrent load, and real-room response latency remain unmeasured
for this optional backend.

After caching Kokoro, Whisper `base`, and VoxLock weights, reproduce offline:

```bash
HF_HUB_OFFLINE=1 uv run --extra isolation verify_noisy_speech.py
```

The script creates `.speech-eval/results.json`, the synthetic reference, and
`synthetic-clean.wav`, `synthetic-crowd-mix.wav`, `synthetic-isolated.wav` under
`bot/.speech-eval/`. These generated files are ignored by Git; rerunning creates
them in another checkout. The synthetic reference is only for this diagnostic,
not for enrolling a real player.

All **63 regression tests** pass locally, including optional backend selection,
reference validation before model download, worker ownership, cancellation,
stream reset, 48 kHz resampling, and explicit filter failure reporting. Ruff,
format checks, and Pyright pass. CI's Python 3.12 job now includes the isolation
extra; the browser-only jobs keep minimal dependencies. The real-model
diagnostic also passed offline. No physical microphone was recorded.

## Acceptance test at the cabinet

Use the same known phrases and placements for each filter, including the full
game titles, wake phrases, short commands, and natural pauses. Test several
players and French/English utterances at the actual distance. Compare target
alone, bystanders alone, simultaneous speakers, quiet player/loud bystander,
and game/assistant playback at several room levels. Include a new player after
re-enrollment and a deliberately incorrect reference.

Measure target word errors and correct game selection separately. Count false
wakes, bystander words accepted, quiet words dropped, and time from the end of
speech to the response. Monitor CPU, RSS, and latency over sustained sessions
with Whisper, isolation, Ollama, and Kokoro running together. Accept a filter
only when improved recognition does not come with unacceptable missed speech
or latency. Keep the standard Whisper model for this comparison before trading
accuracy for the compact profile's smaller footprint.

For unattended walk-up use, the next implementation work is controlled
per-player enrollment or a microphone/button interaction that selects the
player reliably. The current optional backend supplies the signal-processing
and failure-handling foundation for that work.
