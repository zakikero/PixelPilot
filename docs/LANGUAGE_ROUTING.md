# English and French voice sessions

PixelPilot selects one language when a session starts. The same profile controls
Whisper recognition, the LLM response instruction, Kokoro synthesis, tool
descriptions, and fixed spoken confirmations. A runtime `set-language` message
can select a new profile on the same connection after the old turn finishes.
Unity integration is implemented on the paired player-context branch. See the
[implementation report](PLAYER_CONTEXT_IMPROVEMENT/IMPLEMENTATION_REPORT.md).

| Flag | Recognition | Voice | Synthesis language |
| --- | --- | --- | --- |
| `fr` | French | `ff_siwis` | `fr-FR` |
| `en` | English | `af_heart` | `en-US` |

The game setting is authoritative. The LLM is instructed to retain the selected
language if the player uses another language. On capable Unity clients, an explicit
switch request invokes `changer_langue`, updates the canonical setting and follows
the existing runtime synchronization path. A preference acceptance is separate from
the final speech-profile acknowledgement. This is a model instruction, not a
deterministic guarantee of generated text; test
the deployed Ollama model before accepting its language adherence. A recognizer
forced to one language also may not transcribe an opposite-language utterance
accurately.

**Select a language without Unity**

From `bot/`:

```text
uv run bot.py --language en
uv run bot.py --language fr
uv run --extra local bot.py -t local --language en
```

For WebRTC, connect the normal browser client at `/client/`. `--language` sets
the default for new sessions. `PIXELPILOT_LANGUAGE=en` is equivalent; an explicit
CLI flag overrides that environment variable. The configured default is French.

Precedence: client flag, then CLI/environment default, then `language.default`.
Only the exact strings `en` and `fr` are accepted. An omitted field uses the
default; an explicitly empty, null, unsupported, or non-string field fails.

**Client contract for the later Unity change**

Add `request_data` to the existing direct offer, without a separate start call:

```json
{
  "sdp": "<existing SDP>",
  "type": "offer",
  "pc_id": null,
  "restart_pc": false,
  "request_data": {"language": "en"}
}
```

Other request metadata is accepted alongside `language`. Pipecat 1.12.0 passes
this object to `SmallWebRTCRunnerArguments.body`. PixelPilot validates it before
audio-filter or model initialization. The built-in runner already negotiated
the offer when the bot starts, so invalid language input closes the peer and
logs an error; it does not produce a dedicated HTTP 400 response.

The session log records the resolved language, selection source, STT code, and
TTS voice. There is no shared mutable current-language variable.

**Runtime changes on the same connection**

Send an RTVI `client-message` with `data.t: "set-language"` and
`data.d: {"language": "en"}` or `fr`. The server gates new microphone turns,
finishes existing work and playback, updates all language-dependent services
and tool state, verifies the applied settings, and returns a correlated
`server-response` with `ok: true` and `status: "applied"`. A `get-language`
client message reports confirmed and pending language state.

Every Ollama inference also repeats the current application language beside the
latest player question. This short reminder counters a small model imitating
the language of earlier replies after a switch. It is added to a copy of the
outgoing request, so saved transcripts and conversation history retain their
original content and tool exchanges. Requests without a player turn receive
the same language instruction for the greeting.

The complete message formats, error codes, timeout/retry behavior, and Unity
state handling are in [Unity runtime language integration](UNITY_RUNTIME_LANGUAGE.md).
The default deadline is `runtime.language_change_timeout_secs: 120.0`.
Suppressed microphone input is discarded rather than buffered; clients should
wait for the matching success before starting a fresh utterance.

Test English → French → English during spoken replies, on one connection:

```text
uv run verify_runtime_language.py --languages en fr en
```

This saves `runtime-language-switches.json` and per-turn WAVs in `.speech-eval/`.

**Configuration and migration**

The checked-in configuration and built-in profile defaults use:

```yaml
language:
  default: fr
  profiles:
    en:
      tts_voice: af_heart
      tts_language: en-US
      stt_initial_prompt: "Sea Wolf games: Classic, Reborn, Escape and Hunt."
    fr:
      tts_voice: ff_siwis
      tts_language: fr-FR
      stt_initial_prompt: "Les jeux Sea Wolf : Classic, Reborn, Escape et Hunt."
```

The entire language block may be omitted to use these defaults. Supplied
profile blocks must contain a voice and matching synthesis language; a null
`stt_initial_prompt` disables the spelling hint. Recognition uses the profile's
`en` or `fr` key. Shared Whisper model/device/compute settings and Kokoro speed
remain in their existing sections. The compact profile remains multilingual.

Cold local inference uses two bounded deadlines: `whisper.transcription_wait_secs`
(30 seconds by default, plus five seconds for the turn-controller fallback) and
`kokoro.audio_context_timeout_secs` (30 seconds). These replace short framework
defaults that can expire before the first local transcript/audio arrives. A
final transcript bypasses the remaining recognition wait; completed synthesis
explicitly closes its audio context. These values are conservative safety nets,
not measured P99 latency claims.

For custom configuration files, remove `whisper.language`,
`whisper.initial_prompt`, `kokoro.voice`, and `kokoro.language`. Move the hint,
voice, and synthesis language into the profiles above, and set
`language.default`. Old fields fail with migration instructions rather than
silently overriding a profile.

`ollama.system_instruction` now contains shared reference facts and tool rules.
Language-specific style, output rules, and examples live in
`bot/pixelpilot/prompts.py`. Custom prompts should not include instructions to
automatically switch languages or contradict the selected session language.

Tool names, arguments, game IDs, and Unity action messages stay compatible.
Known legacy French cabinet results are rendered in the selected language.
Unknown client text is logged but is not spoken verbatim; the agent uses a
localized generic confirmation or error without guessing game or volume state.

**Verification without Unity**

Automated tests cover preference precedence, invalid input before allocation,
session isolation, service construction, localized tools, and stable wire IDs:

```text
uv run python -m unittest discover -s tests -v
uv run ruff check .
uv run pyright
```

With Ollama running and the configured model installed, exercise real
recognition and synthesis through the in-memory pipeline:

```text
uv run verify_runtime.py --language en
uv run verify_runtime.py --language fr
```

Use `--profile compact` for cached CPU Whisper. Each run writes a WAV and JSON
report under `bot/.speech-eval/`, including recognized text, reply, resolved
profile, and observed service settings. `--text` overrides the input sentence
for additional questions. It does not make this a real microphone test.

To test the actual connection flag, start the bot and then run these sequentially
in another terminal against the same server:

```text
uv run verify_webrtc_language.py --language en
uv run verify_webrtc_language.py --language fr
```

The headless client sends the offer flag, completes chat/RTVI readiness and
pings, sends audio, and captures returned audio and transcripts. It also
acknowledges arcade commands with a simulated cabinet result; it never launches
a real game. `--endpoint` selects another offer URL. `--input-wav` accepts
human-recorded mono 16-bit PCM at 16 kHz instead of synthesizing input.

For repeatable plumbing checks without Ollama, run
`uv run tests/fixtures/ollama_stub.py` separately, set
`OLLAMA_BASE_URL=http://127.0.0.1:17861/v1`, and run:

```text
uv run verify_runtime.py --profile compact --ollama-model fixture --language en
uv run verify_runtime.py --profile compact --ollama-model fixture --language fr
```

The fixture recognizes the Hunt test question and returns a fixed response in
the prompted language. It verifies transport/routing/STT/TTS plumbing, not
language-model behavior. For WebRTC fixture checks, also use a temporary bot
configuration with `ollama.model: fixture` and the fixture host.

Before the Unity release, review both recordings and run several turns with the
real deployed model and human speakers. Include ordinary questions, game names,
tool confirmations/errors, and opposite-language requests. Synthetic speech and
fixture outputs alone cannot establish real-model language adherence, headset
playback, accent quality, or arcade-noise performance.

**Verification results, 2026-11-10**

The agent changes were tested from the Windows workspace using the existing
WSL Python 3.12/Pipecat 1.12.0 environment and cached models. No Unity source
changes were made.

| Check | Observed result |
| --- | --- |
| Automated regression suite | 125 tests run; 113 passed, 12 optional audio/isolation checks skipped |
| Ruff | All checks passed |
| Type checking of changed Python files | Zero errors |
| In-memory speech | English and French produced transcripts and non-silent WAVs with the selected voices |
| Actual WebRTC offer flag | Separate `en` and `fr` sessions passed through the same running server, with zero reported pipeline errors |
| Production recognition profile | CUDA `large-v3-turbo`, INT8, exercised with the deterministic LLM fixture |

Captured artifacts are local and ignored by Git:

- `bot/.speech-eval/runtime-en.json` and `runtime-en.wav`
- `bot/.speech-eval/runtime-fr.json` and `runtime-fr.wav`
- `bot/.speech-eval/webrtc-en.json` and `webrtc-en.wav`
- `bot/.speech-eval/webrtc-fr.json` and `webrtc-fr.wav`
- `bot/.speech-eval/unit-tests.log` and `webrtc-server.log`

Cold-start tests initially exposed recognition completing after the framework's
short turn fallback, and English synthesis exceeding its three-second context
idle deadline. The bounded recognition/turn and synthesis deadlines described
above resolved those observed failures in subsequent production-profile runs.

The English production-profile test recognized the complete test sentence.
The French synthetic input's English game title was misrecognized (for example,
`N.C. Wollfeur` instead of `Sea Wolf Hunt`). The fixture requires the French
aim/fire question rather than exact recognition of that title; its successful
response must not be read as evidence that a real LLM would resolve that title
correctly. Game-name and accent quality still require human-speech testing.

There was no reachable real Ollama service during this pass. The fixed fixture
responses verify routing and actual STT/TTS/media, not model language adherence
or multi-turn answer quality. Real-model checks, human listening, local physical
microphone playback, and Quest/Unity acceptance remain pending. A full project
type check also encounters the environment's absent optional `voxlock` imports;
the changed files pass type checking against the installed dependencies.

**Runtime-switch verification, 2026-11-10**

The headless runtime verifier completed English → French → English through one
WebRTC peer connection using the cached CUDA `large-v3-turbo` recognizer,
Kokoro, and the deterministic Ollama fixture. Both change requests were sent
while the previous response was speaking. Both correlated acknowledgements
arrived after that response stopped; subsequent `get-language` queries matched.
All three turns returned audio and transcripts, with no pipeline errors.
Loaded server service instances and conversation history were retained.

The regression suite now runs 141 tests: 129 passed and 12 optional checks were
skipped. Runtime protocol tests exercise real Pipecat workers and flush barriers,
including busy recognition/generation/playback, input suppression, invalid
flags, voice validation, duplicate IDs, bounded caching, timeouts, failed
updates, and cleanup. Lint and type checking of changed files are also run.

Recordings are `runtime-switch-1-en.wav`, `runtime-switch-2-fr.wav`, and
`runtime-switch-3-en.wav`; their report is `runtime-language-switches.json` in
`bot/.speech-eval/`. Real Ollama language adherence and physical headset/human
speech acceptance remain pending, including the French game-name recognition
limitation noted above.

**Response-language reinforcement, 2026-11-10**

The real local `llama3.2:3b` model reproduced the reported mismatch: it replied
in the language of prior conversation turns despite receiving an updated system
instruction. A current-language reminder attached to the latest player message
on every inference corrected the four reproduction cases, including a French
request explicitly asking for French while English was selected.

After the fix, twelve real-model generations across three seeds used the
selected language. A real WebRTC English → French → English run also completed
on one peer using the compact CPU Whisper profile, the real Ollama model, and
Kokoro. Both changes were requested during the previous reply and acknowledged
after it finished. All three turns returned speech and transcripts, and the
report contained no pipeline errors. These runs verify the observed response
language; they do not certify every game answer or physical headset playback.

The regression suite ran 145 tests with 133 passing and 12 optional checks
skipped. New request-level checks cover repeated language changes, preserved
history, tool results, multimodal content, and initial greetings. Lint and type
checks of the changed Python files passed. Local evidence is in
`bot/.speech-eval/verify_language_enforcement.json`,
`language-enforcement-unit-tests.log`, and
`language-enforcement-media/runtime-language-switches.json`.

Update the running PixelPilot process or rebuild its container from this
revision to use the fix. The Unity language message contract is unchanged.

**Agent-context merge verification, 2026-11-10**

Merged `amelioration-agent` into `feat/eng-fr-speech`. The Sea Wolf host
personality, updated game facts, action rescue/validation, short history and
French pronunciation improvements are retained. The game setting continues to
select the response language; the incoming prompt's conversational language
switching rule is replaced by the existing application-controlled language rules.
Launch encouragements, clarification/error replies and generic-offer fallbacks
follow the active language after every switch. Pronunciation respelling applies
only to French speech and follows the live session setting.

The combined regression suite ran 196 tests: 184 passed and 12 optional checks
were skipped. Ruff and targeted type checks of the merged Python sources and
language regression tests passed. The real local `llama3.2:3b`, compact CPU
Whisper and Kokoro completed English → French → English over one WebRTC peer.
Both switches were requested during speech and acknowledged after playback
finished. All three turns returned speech and transcripts with no reported
pipeline errors. The compact French recognizer again misheard the game title,
and the model answered about Classic instead of Hunt; this run verifies
switching and the observed response language, not game-answer accuracy or
headset playback. The production CUDA recognition profile is unchanged.

Local evidence is in `bot/.speech-eval/agent-merge-tests.log`,
`agent-merge-server.log`, and
`agent-merge-media/runtime-language-switches.json`. No Unity source changes
were required for this backend merge.
