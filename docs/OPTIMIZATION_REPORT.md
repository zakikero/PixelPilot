# PixelPilot optimization and reliability report

Follow-up: [speech in noisy rooms](NOISY_SPEECH.md) covers the later optional
voice-isolation backend and competing-speaker tests. Measurements below describe
the original optimization change; the optional model adds a separate cache.

Review and implementation date: **2026-10-27**.
Branch: **`optimize/pipecat-efficiency-resilience`**.
Base revision: **`1687b1d`**, the fetched `origin/main` at the start of this work.
Framework: **Pipecat 1.12.0**, retained and tested with Python **3.12.3** on WSL2.

The implementation removes repeated audio analysis, moves Whisper decoding off
the event loop, and adds bounded work, request deadlines, history limits, and
deterministic failure cleanup. The measured Python environment shrank from
6.35 GiB to 1.08 GiB with local audio, or 1.01 GiB for the browser selection;
most of that reduction is stale-package cleanup, as explained below.
**45 regression tests pass.** Real Ollama speech verification remains incomplete:
the configured 3B model is missing and the installed 8B model timed out.

## Scope and approach

The work addresses three practical problems: expensive or duplicated processing,
failure paths that leave an unattended assistant silent, and unnecessarily large
installations. It includes implementation, regression tests, a reproducible
synthetic speech check, updated setup instructions, and deployment templates.

The original local `main` was 15 commits behind its remote reference. I fetched
the remote and created this branch from the latest available `origin/main`, so
the work includes the existing WebRTC and configuration fixes. I did not move,
merge into, or commit on `main`.

I reviewed current official Pipecat documentation and the actual installed
1.12.0 source. The latter matters because forwarding a keyword to a service does
not necessarily configure its underlying client. The compatibility adapters in
[services.py](../bot/pixelpilot/services.py) and [local_audio.py](../bot/pixelpilot/local_audio.py)
are deliberately tied to that pin; changing Pipecat requires rechecking them.
This report supersedes implementation-status claims in the historical
[failsafe review](FAILSAFE.md). That review is retained as supporting history.

## Implemented changes

### 1. Keep Whisper inference off the event loop

Faster Whisper returns a lazy segment generator. Pipecat 1.12.0 sends the initial
`transcribe()` call to a thread, but consumes its generator in the async
function. The work performed during iteration can therefore block signaling,
timers, cancellation, and every other conversation sharing the process. The
[Faster Whisper documentation](https://github.com/SYSTRAN/faster-whisper#usage)
explicitly describes lazy transcription; the relevant Pipecat implementation is
the [pinned Whisper service](https://github.com/pipecat-ai/pipecat/blob/v1.12.0/src/pipecat/services/whisper/stt.py).

`ThreadedWhisperSTTService` performs PCM conversion, the transcription call, and
segment consumption on one dedicated inference thread. It retains Pipecat's
transcription tracing, frame shape, timestamp, language handling, speech
probability filtering, and processing metrics. A `finally` block closes metrics
when inference fails. Disabling the speech-probability threshold now correctly
keeps segments rather than discarding all of them.

Inference remains serialized. Cancelling an await does not kill CTranslate2;
cleanup joins the actual work off the event loop and releases the model
reference before the session finishes. This prevents a cancelled Whisper job
from overlapping the next admitted session. A permanently stuck native call
still requires external process termination.

The controlled test uses a deliberately slow lazy generator. It verifies that
both the initial call and iteration run on the same non-event-loop thread while
an async ticker continues to run. Another test cancels an active inference and
verifies that cleanup cannot complete before the native work is released.

### 2. Bound speech buffering and remove duplicate detection

The pipeline previously constructed two Silero analyzers: one before segmented
Whisper and another inside the user aggregator. It now keeps **one** upstream
analyzer and passes its speech-boundary frames through to the aggregator. The
VAD processor before Whisper is retained because it supplies the boundaries
needed to construct transcription segments. This follows the separation of
VAD, transcription, and turn strategies described in
[Pipecat's speech input guide](https://docs.pipecat.ai/pipecat/learn/speech-input).

The new limits allow one active inference and **two pending segments**, with
**30 seconds of continuous speech** per segment. When either limit is exceeded,
the service reports an explicit permanent session failure and cancels instead
of silently dropping speech or growing its segment queue indefinitely. These
are configurable cabinet defaults; dictation and very slow CPUs may need
different limits.

These limits cover this service's raw speech buffering. They do not cap all
framework queues, native model allocations, the Ollama process, or total RSS.
The tests exercise both queue overflow and continuous-speech overflow.

Slow recognition also exposed a turn-ordering problem: a wake phrase could
finish decoding while its following question was still queued, allowing an
early greeting and then expiration of the wake window before the question
arrived. The adapter now coalesces transcripts while further speech is queued
or actively being captured, up to three decoded
segments with the default queue limit, before emitting a final transcript.
Coalescing ignores the graceful-stop sentinel and has a segment-count bound
so steady input cannot postpone output indefinitely. Dedicated regressions
cover queued and still-spoken wake-plus-question ordering, continuous queued
input, and graceful-stop sentinel handling.

### 3. Make turn completion less expensive

The default stop strategy is now Pipecat's `SpeechTimeoutUserTurnStopStrategy`
with a 0.6-second speech timeout. This avoids loading and running Smart Turn's
additional ONNX analyzer. It waits for a transcript as well as its silence
policy; it does not intentionally submit an empty or unfinished transcript.

The tradeoff is that a silence policy has less semantic understanding of
mid-sentence pauses. `turns.stop_strategy: smart_turn` restores the existing
semantic detector. The new default should be evaluated with real arcade
phrases and noise. The bundled Smart Turn file remains part of Pipecat's wheel,
so this change principally avoids live model loading and inference; it does
not remove that file from the installation.

The standard profile keeps the existing Whisper `large-v3-turbo`, CPU INT8,
automatic language detection, Kokoro voice, and Ollama model selection. A new
**opt-in compact profile** uses multilingual Whisper `base` on CPU INT8.
Use `uv run bot.py --profile compact` or `PIXELPILOT_PROFILE=compact`.
The profile does not change Ollama or delete cached models.

Whisper's documented `hotwords` and `initial_prompt` settings are also exposed.
Hints are disabled by default after the compact synthetic check showed that
name hints alone did not reliably recover the wake phrase. Exact wake
phrase matching makes recognition of those names operationally important;
smaller models must be checked for missed activations, not just speed.
The compact model transcribed the synthetic name as "see Wolf". The wake list
now explicitly accepts `hey see wolf`, the same spoken phrase with that observed
spelling, while retaining the original phrases. This is a configured alias;
there is no broad fuzzy matching or automatic activation on the name alone.
The [Whisper service reference](https://docs.pipecat.ai/api-reference/server/services/stt/whisper)
describes the local backend and its settings.

### 4. Put explicit limits on Ollama requests

`BoundedOllamaLLMService` overrides the actual client factory. It configures:

| Control | Default | Purpose |
| --- | --- | --- |
| Connect timeout | 3 seconds | Detect an unreachable server promptly |
| Other HTTP I/O timeout | 15 seconds | Bound individual stalled I/O operations |
| SDK retries | 1 | At most two initial HTTP request attempts |
| Complete generation deadline | 60 seconds | Bound the entire streamed generation, including initial retries |
| Output limit | 160 tokens | Enforce a response-size budget beyond the system prompt |
| Client pool | 2 connections, 1 keepalive | Avoid the much larger generic service pool |

The service disables Pipecat's separate timeout retry path to keep one retry
budget. The SDK can retry transient initial request failures; it does not replay
a partially streamed answer. The outer deadline also catches a stream that
continues sending small chunks and would therefore evade a per-read timeout.
Normal interruption and disconnect cancellation continue to propagate.

Cleanup explicitly closes the HTTP client. Tests use the real SDK against a
local fake transport: 503 then success takes two requests, 400 takes one,
partial-stream failure is not replayed, and a stalled stream times out and closes.
The reason for the override is visible in the
[pinned compatible-client factory](https://github.com/pipecat-ai/pipecat/blob/v1.12.0/src/pipecat/services/openai/base_llm.py).
All calls remain directed at the configured Ollama server through its
[OpenAI-compatible local interface](https://docs.ollama.com/api/openai-compatibility).

Transient request errors remain recoverable for subsequent user turns; permanent
service errors terminate the session. There is no automatic spoken apology,
second LLM provider, or new cloud dependency. Browser clients can receive
Pipecat's existing error events; local errors remain visible in logs.

### 5. Bound conversation history without another inference job

[history.py](../bot/pixelpilot/history.py) limits the messages submitted at each generation
to **24 messages** and **24,000 serialized characters**. It removes oldest
complete user turns, preserving system/developer instructions and keeping tool
calls and their results in the same turn. An oversized newest turn is rejected
instead of silently truncating its contents or splitting a tool exchange.

The current app uses ordinary chat messages. Provider-specific message objects
are rejected explicitly rather than corrupted. Instructions configured through
the service remain separately supplied by Pipecat. An assistant reply may be
added after a request, so the stored context can temporarily exceed the request
message count until the next request is trimmed.

This policy avoids the extra inference and failure surface of summarization.
It deliberately forgets old turns and does not provide persistent personalization.
Character counts are not token counts; this also does not configure Ollama's
native context/KV-cache allocation. The regression suite simulates 1,000 turns
and checks complete tool-exchange preservation and oversized-turn rejection.
Pipecat's [context management guide](https://docs.pipecat.ai/pipecat/learn/context-management)
provides the framework context/aggregator model used here.

### 6. Make failures visible and preserve cleanup

The worker now uses `ProcessorUnusablePolicy.CANCEL`. It records permanent
errors and raises `SessionFailedError` after cleanup, giving local mode an
unsuccessful exit status that a supervisor can observe. Deliberate session
termination remains successful. Error logs include a session identifier,
processor, category, permanence, and message. This uses the lifecycle described
in [Pipecat's error handling guide](https://docs.pipecat.ai/pipecat/fundamentals/error-handling).

Heartbeats and service metrics are enabled. A missing heartbeat cancels the
session and becomes a failed outcome. The final heartbeat window is **90
seconds**; configuration validation requires at least five seconds more than
the complete generation budget. The first synthetic check caught an overly
short 30-second watchdog, which could expire while a valid generation was
still within its budget. The relationship is now validated rather than left as
an undocumented tuning dependency. Heartbeats cannot detect a blocked event
loop until that loop resumes; see the
[Pipecat heartbeat documentation](https://docs.pipecat.ai/api-reference/server/pipeline/heartbeats).

Local listening has **no inactivity expiry**. Browser sessions use **300 seconds**
of inactivity by default to release abandoned session resources; set
`runtime.webrtc_idle_timeout_secs: null` for an indefinite browser session.
This is separate from the five-second wake phrase window.

Heavy model constructors run in threads. Startup cancellation retains ownership
until loading finishes and its result is cleaned up. `AsyncExitStack` releases
already-created services if a subsequent constructor fails. A process-local
admission slot covers the entire starting/active browser session, so a second
connection cannot start loading another set of models. It receives a best-effort
busy message and is disconnected; this is not an HTTP 409 admission API, and
delivery of a pre-ready data-channel message is not guaranteed. Multiple server
processes still need external coordination.

Peer cleanup runs even when configuration or model startup fails. A disconnect
exception is logged without replacing an earlier failure. Stateful processors
and conversation history remain independent per session.

### 7. Fix local playback cleanup and device discovery

`DrainingAudioOutputTransport` first stops framework tasks, joins the native
write executor, then stops and closes the stream. The original
[Pipecat local transport](https://github.com/pipecat-ai/pipecat/blob/v1.12.0/src/pipecat/transports/local/audio.py)
could close a stream while a cancelled coroutine's native write was still running.
The controlled regression verifies the order `write finishes → stop → close`.

Local startup validates selected input/output indexes and channel direction.
Unavailable devices produce an actionable field-specific error, and the shared
PortAudio instance is terminated after pipeline cleanup or construction failure.
The device-list utility uses PyAudio, the same binding used by the transport,
instead of maintaining a separate sounddevice dependency.

The existing Linux probe-noise suppression is retained: successful discovery is
quiet, failures replay diagnostics, and runtime errors remain visible. No custom
PortAudio library was built. Physical device playback remains a deployment
acceptance check; fake-stream tests establish ordering, not hardware reliability.

### 8. Validate configuration before allocating models

[settings.py](../bot/pixelpilot/settings.py) validates required sections, unknown fields,
strict booleans/integers, nonblank strings, language-code syntax, finite numeric
ranges, compatible CPU compute settings, URL shape, wake phrases, and the
watchdog/generation relationship. Errors identify the file and field.

`--config`/`PIXELPILOT_CONFIG`, `--profile`/`PIXELPILOT_PROFILE`,
`OLLAMA_BASE_URL`, and `LOG_LEVEL` provide documented overrides. Environment
values are validated, and process environment values take precedence over `.env`.
`--help` no longer imports the ML services or reads model configuration.
For WebRTC, service-module imports occur before HTTP startup, with actual
model constructors still deferred to session startup in threads. This avoids
moving a cold Python import stall onto the first connected client's event loop.

`uv run bot.py --check` validates settings and checks Ollama's model inventory
without generating a response. The same inventory preflight occurs before
model allocation for a conversation. It does not establish inference readiness
or warm the LLM. An actual environment mismatch was detected: configuration
requests `llama3.2:3b`, while the reachable server contained only `llama3.1:8b`.
The command exited unsuccessfully with the required `ollama pull` instruction.
Live checks use an explicit temporary 8B override; the configured 3B model was
not silently replaced or downloaded.

## Storage measurements and packaging

The table uses allocated disk reported by separate `du -sk PATH` measurements.
One GiB is 1,048,576 KiB. Values include this environment's development tools
and generated bytecode; other platforms and fresh installations will differ.

| Item | Measured allocated size | Interpretation |
| --- | ---: | --- |
| Existing virtual environment before synchronization | 6,660,948 KiB, about 6.35 GiB | Contained stale Torch/CUDA and old service packages |
| Browser environment after exact synchronization | 1,054,976 KiB, about 1.01 GiB | 123 installed distributions at measurement time |
| Environment including optional local audio | 1,134,352 KiB, about 1.08 GiB | Adds PyAudio, RNNoise, and their supporting dependencies |
| Cached multilingual Whisper `base` | 144,460 KiB, about 141 MiB | Compact profile's recognizer cache |
| One cached `large-v3-turbo` repository | 1,583,708 KiB, about 1.51 GiB | Standard profile's recognizer cache |

The measured browser environment reduction is approximately **84.2%**. This is
not an 84.2% reduction in the complete system, runtime RAM, or the already-clean
upstream dependency graph. Most of it comes from applying exact `uv sync` to a
stale environment; upstream had already removed many unused requirements.
This branch additionally makes local audio optional and removes sounddevice,
so browser deployments avoid PyAudio, RNNoise, and the latter's analysis/plotting
dependency chain. Optional dependencies are selected explicitly using
[uv's supported extras mechanism](https://docs.astral.sh/uv/concepts/projects/dependencies/#optional-dependencies).

The workspace also contained **5,964,505,594 bytes, about 5.55 GiB**, of ignored
CUDA/cuBLAS/cuDNN `.deb` installers. They remain intact. The Hugging Face cache
contains several recognizers, including two large-v3-turbo repository caches;
the Ollama server reports an approximately 4.92 GB 8B model. These are separate
from the Python environment. Removing unneeded installers or unused model
versions is a further storage decision, not a measured saving made by this patch.
Shared uv caches and hard links also mean virtualenv `du` differences do not
necessarily equal filesystem free-space changes.

The new `.dockerignore` uses an allowlist to exclude environments, caches,
installers, tests, and `.env` from the build context. The Dockerfile replaces
the broad cloud base with a two-stage Python slim build, installs only runtime
dependencies, runs as an unprivileged user, and supports a persistent model-cache
volume. Its health check checks HTTP liveness only. The base can be overridden
with a tested image digest; the supplied Python tag itself remains mutable.
These changes follow Docker's
[build-context exclusion mechanism](https://docs.docker.com/build/concepts/context/#dockerignore-files).
**No container image-size or startup claim is made:** Docker Desktop integration
is unavailable in this WSL distribution, so the image has not been built here.

The optional [systemd user service](../deploy/pixelpilot.service) adds an inventory
preflight, restarts unsuccessful local exits after five seconds, limits repeated
starts to three per five minutes, and permits external termination after a
45-second stop budget. The unit was syntax-verified, not installed or enabled.
Native crashes, permanent native hangs, and complete process failure require
this kind of external supervision; async recovery cannot replace it.

## Verification and reproducibility

| Verification | Result and scope |
| --- | --- |
| Automated regression suite | **45 tests passed**, no skips, in 2.959 seconds; both transports with local extras installed |
| Ruff / formatting / Pyright | Lint passed; all 16 Python files formatted; **0 type errors and 0 warnings** |
| Lockfile and installed dependency compatibility | Lockfile check passed; all **137 installed distributions** compatible |
| Optional systemd user unit | `systemd-analyze --user verify` passed; unit not installed |
| Configured 3B model inventory | Missing; preflight fails clearly before allocating models |
| Real cached Kokoro | Produced one 24 kHz audio frame containing 58,368 PCM bytes for a short phrase |
| WebRTC HTTP / client / signaling | `/status`, `/client/`, and SDP offer returned HTTP 200; silent peer received `bot-ready` |
| Overlapping WebRTC conversation | Second peer did not become ready; admission test confirms that it cannot allocate another pipeline |
| Disconnect / reconnect | A subsequent peer became ready; HTTP server remained available |
| Real 8B Ollama generation | Failed within the bounded retry/I/O policy, approximately 30.9 seconds in the observed attempt; `/api/ps` later reported no loaded model |
| Complete speech plumbing with deterministic LLM fixture | Passed: real VAD, wake recognition, Whisper `base`, compatible HTTP streaming, Kokoro, and captured output audio |
| Container and physical cabinet audio | Not verified in this environment |

In the final silent-peer probe, readiness was observed within 2.226 seconds of
starting the offer exchange. The largest of 12 HTTP status checks during startup
was 938.8 ms; startup is responsive but not free from first-use scheduling delays.
The overlapping client's local ICE state still read `connecting` after two
seconds, despite not being admitted. The busy log, unit test, and successful
third connection support admission/cleanup behavior; they do not establish an
immediate busy indication in every browser UI.

The successful compact replay used the explicitly named `fixture` HTTP backend,
**not an actual language model**. It captured 209,280 output PCM bytes and the
fixed reply "Ready, player one. Watch the ghosts!". The software response-start
estimate was 2,710.9 ms for that single synthetic turn; the full session including
cached model loading took 8.343 seconds. The largest observed 20 ms ticker
interval was 539.9 ms, so this is not evidence that all first-use work is
nonblocking. These figures are diagnostic observations with a stubbed LLM,
not production latency, recognition accuracy, or before/after speedup claims.

The earlier compact replay missed the original exact spelling and produced no
reply; adding hotwords alone did not correct that recording. The explicit
homophone alias then activated successfully in the fixture-backed replay.
The strict final fixture received one complete question on its first request:
"Hey, see Wolf. Give me one quick tip for playing Pac-Man." An earlier probe
exposed a wake-only request while the question was still being captured; the
additional coalescing condition and regression address that case.
The large recognizer did identify the original wake phrase, but its delayed
segments exposed the ordering issue now covered by coalescing regressions.
Real Ollama generation did not complete, so a complete spoken turn using the
actual language model remains a deployment acceptance check.

From `bot/`, the principal repeatable checks are:

```bash
uv sync --locked --extra local
uv run --no-sync python -m unittest discover -s tests -v
uv run --no-sync ruff check .
uv run --no-sync ruff format --check .
uv run --no-sync pyright
uv lock --check
uv pip check
```

The new GitHub Actions workflow checks Python 3.11/3.12/3.13 with browser and local
dependency selections. It has not been run on GitHub during this work. The
local tests use controlled components and HTTP transports; they do not require
a microphone, speakers, paid APIs, or model downloads. Threaded async tests ran
outside the execution sandbox because it prevented their thread-completion
wakeups and executor shutdown from completing normally.

For a real model pipeline, the new [runtime replay](../bot/verify_runtime.py)
generates synthetic speech with Kokoro and passes it through the actual VAD,
wake strategy, Whisper, Ollama, Kokoro, and output-buffering path. It captures
response audio in memory:

```bash
HF_HUB_OFFLINE=1 uv run verify_runtime.py --profile compact
# To verify using another model already present on the local server:
HF_HUB_OFFLINE=1 uv run verify_runtime.py --ollama-model llama3.1:8b
```

`HF_HUB_OFFLINE=1` requires an existing Whisper cache; Kokoro's model files must
also be provisioned already to avoid a first-use download. The replay does not
measure browser/device latency, room acoustics, word-error rate, or p50/p95
performance. Synthetic single-turn timings must not be presented as cabinet
benchmarks. The detailed measurement plan remains in [PERFORMANCE.md](PERFORMANCE.md).

To reproduce the deterministic-backend check without claiming LLM inference,
start the fixture in one terminal and run the compact replay in another:

```bash
uv run tests/fixtures/ollama_stub.py
```

```bash
OLLAMA_BASE_URL=http://127.0.0.1:17861/v1 HF_HUB_OFFLINE=1 \
  uv run verify_runtime.py --ollama-model fixture --profile compact
```

The fixture checks that the application submits the recognized Pac-Man question
and the enforced output-token limit. It serves a fixed reply, listens only on
localhost, and is never selected by normal application startup. All temporary
servers used in verification are stopped after the probes.

## Remaining deployment acceptance work

1. Provision the configured Ollama model and verify cold and warm generation
   against the selected timeouts. Inventory success alone does not prove inference.
2. Compare standard and compact recognition on game names, accents, missed wake
   phrases, and arcade noise. Keep standard if compact's error rate is unacceptable.
3. Measure audible response latency and sustained memory, tasks, descriptors, and
   threads across repeated connections, interruptions, and failures on the cabinet.
4. Validate physical local devices, device unplugging, WSLg audio, and shutdown
   during playback. Controlled tests do not establish native-driver behavior.
5. Build and test the container, pin a release base digest, and provision persistent
   model caches. Docker verification was unavailable here.
6. Add authenticated admission/readiness endpoints if moving beyond the Pipecat
   development runner. The process-local slot and `/status` are limited in scope.
7. Review native Kokoro/VAD cancellation and thread lifetime under repeated
   interruptions. This patch joins Whisper and local playback work explicitly;
   it does not make every upstream native worker forcibly cancellable.

To discard the source changes, return to the previous branch. To reconstruct its
Python dependencies, synchronize that branch's lockfile and extras; switching
branches alone does not restore an ignored `.venv`. No model caches, installers,
service configuration, or deployment were deleted or activated by this work.
