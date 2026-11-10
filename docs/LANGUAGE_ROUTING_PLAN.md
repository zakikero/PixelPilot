# English and French agent implementation plan

Status: agent implementation completed on 2026-11-10. Automated tests and real
English/French speech and WebRTC routing have been exercised with a deterministic
LLM fixture. Real Ollama language adherence and human/headset acceptance remain
pending. See [implementation and verification results](LANGUAGE_ROUTING.md).

The sections below retain the implementation scope and acceptance criteria.
The original startup-only scope below has since been extended with runtime
messages, coordinated updates, and same-connection speech verification. See
[Unity runtime language integration](UNITY_RUNTIME_LANGUAGE.md) for the current
contract; reconnection is no longer required for a normal language change.

Implement and validate language selection entirely in PixelPilot first. A future
Unity change will supply one language value through the existing connection
request. The selected language controls recognition, generated replies, voice,
and fixed spoken messages together.

**1. Agree on the first-version behavior**

- Accept the canonical strings `en` and `fr`.
- Select the language once, before constructing a session's services. Keep it
  fixed until that session ends. A different language initially requires a new
  connection; live changes between turns can be a separate follow-up.
- Keep French as the default when an existing client supplies no language.
- Make the application setting authoritative. Speaking another language,
  mentioning an English game title, or asking the model to switch languages
  must not independently change the session profile.
- Reject an explicitly invalid language, including an empty string, null,
  boolean, unsupported code, or object. Do not silently substitute French.
- Continue using the existing Whisper, Ollama, and Kokoro services. Instantiate
  one Kokoro service using the selected profile.

The language contract is independent of Unity's eventual UI or internal enum.
Unity will translate its setting to `en` or `fr` at the connection boundary.

**2. Add a shared language resolver and profiles**

Add a small `pixelpilot/localization.py` module with typed language identifiers,
profile resolution, and access to localized spoken messages. Resolve the
language once and pass the resulting profile through the session; avoid a
module-level mutable current-language variable.

| Profile value | English | French |
| --- | --- | --- |
| Public flag | `en` | `fr` |
| Whisper language | `en` | `fr` |
| Kokoro voice | `af_heart` | `ff_siwis` |
| Kokoro language | `en-US` | `fr-FR` |
| Whisper spelling prompt | English game-name hint | French game-name hint |
| Reply instruction and examples | English | French |
| Fixed confirmations and errors | English | French |

Add validated `language.default` and per-language profiles to `settings.py` and
`config.yaml`. Move the language-dependent Whisper language/initial prompt and
Kokoro voice/language values into those profiles. Keep shared inference
settings, device selection, speed, timeouts, and audio settings in their
existing sections. Provide built-in defaults for both profiles.

Update the checked-in configuration and affected fixtures together. Document
the migration for custom configuration files and produce actionable validation
errors for the old language fields. Do not retain two competing sources for
the selected voice or recognition language.

Compose an independent effective configuration per session. Applying English
must not mutate the base configuration, another session's state, or a later
French session. The standard/compact performance profile remains independent
of the language profile; both must retain multilingual Whisper models.

**3. Accept the flag now and provide a Unity-free override**

Use the existing direct WebRTC offer endpoint. The future Unity request adds
one field to its current payload:

```json
{
  "sdp": "<existing offer SDP>",
  "type": "offer",
  "pc_id": null,
  "restart_pc": false,
  "request_data": {
    "language": "en"
  }
}
```

Pipecat 1.12.0 forwards `request_data` to `runner_args.body`. In `cli.bot()`,
read and validate the optional language field before opening the transport's
audio filter or allocating inference models. Allow unrelated metadata keys.
An absent body or absent language uses the server default; a supplied
non-object body is malformed.

Add `--language en|fr` and `PIXELPILOT_LANGUAGE` as server-default overrides so
local audio and the existing browser client can test either profile immediately.
Consume the CLI option in PixelPilot rather than forwarding it to Pipecat's
runner. Precedence is:

1. Explicit client `request_data.language` for a WebRTC session.
2. `--language`, otherwise `PIXELPILOT_LANGUAGE`.
3. `language.default`, which defaults to French.

The CLI option sets a default, not a forced override of an explicit client
preference. Local audio uses the same resolver without a client preference.

Include the chosen language, selection source, STT code, and TTS voice in the
session startup log. For invalid session input, log a clear configuration
error and close the peer through the existing cleanup path without loading
models. The built-in runner negotiates the offer before invoking the bot, so
do not promise an HTTP 400 response without adding a custom HTTP route.

**4. Apply the profile across the complete conversation**

Update `voice_pipeline.py` to supply the resolved profile to Whisper, Ollama,
Kokoro, and the arcade bridge before pipeline creation. Leave the selected
language unchanged throughout the conversation.

For the prompt:

- Separate shared Sea Wolf facts and tool rules from language-specific reply
  instructions and example answers.
- Compose one prompt with an explicit instruction to answer in the selected
  language. Remove the current French-default and speech-triggered switching
  rules from the shared material.
- Preserve game mechanics, controller mappings, game names, brevity, and the
  existing rule against unsolicited follow-up questions.
- Localize language-bearing response examples so the English profile is not
  repeatedly instructed to reproduce French answers.

For arcade actions:

- Give `ArcadeBridge` and tool handlers access to the session language, including
  the disconnected/missing-bridge path.
- Localize launch/menu/volume confirmations, timeout messages, validation
  failures, no-op responses, and spoken percentages.
- Preserve tool names, argument keys/enums, command IDs, wire actions, and game
  catalog identifiers. Language changes must not require Unity protocol changes.
- Localize tool descriptions while retaining those stable identifiers, and
  exercise English action requests through the existing intent gate.
- Normalize known legacy Unity result messages into outcomes that can be
  rendered in either language. Existing replies contain human-readable French
  text, so do not blindly send that text to the English voice. For an unknown
  reply, use an accurate localized generic success/failure message and retain
  the original detail in logs. Never invent a resulting volume or game state.
  A future Unity update can provide structured outcome codes and values.

**5. Build tests that do not require Unity**

Start with fast deterministic tests, then run real speech checks. Keep evidence
from mocked routing, actual model inference, and human listening distinct.

| Layer | What to verify |
| --- | --- |
| Resolver/configuration | Both mappings; default French; precedence; malformed flags; unrelated request metadata; useful migration errors |
| Session lifecycle | Client preference reaches pipeline creation; invalid input loads no models and closes the peer; sequential `en`/`fr` sessions do not leak state |
| Service construction | Selected Whisper language/hint, Kokoro voice/language, and Ollama instruction all agree |
| Prompts | Selected-language rule; no conflicting automatic switch rule; unchanged game/controller facts |
| Tools | English and French requests; stable commands; localized success, no-op, timeout, invalid-input, missing-bridge, and legacy-result responses |
| Real speech | Both languages produce intelligible recognition, suitable reply text, and non-silent audio with the selected voice |
| WebRTC boundary | A headless client sends the actual offer flag and receives a spoken response through the existing endpoint |

Extend `verify_runtime.py` with language selection and language-matched inputs.
It currently synthesizes an English sentence using the configured voice; that
must be corrected before it can establish bilingual behavior. Use equivalent
questions about a supported Sea Wolf game in each language.

Capture the requested/resolved language, actual service settings, recognized
text, reply text, and output WAV for each run. Preserve the current performance
measurements, but treat them as diagnostics rather than new latency guarantees.

Use a deterministic Ollama fixture to establish routing and pipeline behavior.
Then test the configured real Ollama model: a fixture cannot prove that
`llama3.2:3b` follows the language rule. Run several turns per language, including
English game names within French sentences and an opposite-language utterance.
Evaluate response language on full sentences, not proper names or isolated
words. If the real model repeatedly drifts, adjust the localized prompt and
retest before calling the feature ready.

Add a small headless Python SmallWebRTC test client using the existing WebRTC
dependencies. Send `request_data.language`, complete the documented chat/RTVI
readiness and ping exchange, replay speech, and capture returned audio. Run
English and French as separate sessions against the same running server.
Do not treat a mocked `RunnerArguments.body` test or an HTTP-only offer test
as proof of the complete signaling/audio path.

Use a fake arcade client for command results so tool confirmations can also be
tested without Unity. Include legacy French results in English sessions.

Finally, listen to the captured WAVs and perform a short live microphone test
in each language. Synthetic speech is useful for repeatability but does not
establish quality with human voices or real arcade noise.

Planned commands, run from `bot/` after implementation:

```text
uv run python -m unittest discover -s tests -v
uv run ruff check pixelpilot tests verify_runtime.py
uv run pyright
uv run verify_runtime.py --language fr
uv run verify_runtime.py --language en
uv run bot.py -t local --language fr
uv run bot.py -t local --language en
```

Also exercise the existing browser with each server default and the headless
WebRTC client with each explicit request flag. Use the target standard profile
for acceptance; compact-profile runs provide an additional compatibility check.

**6. Suggested implementation order and files**

1. Add profile models/resolution and migrate configuration.
   Files: `pixelpilot/localization.py`, `pixelpilot/settings.py`, `config.yaml`.
2. Add CLI/default and request-body selection, including lifecycle tests.
   Files: `pixelpilot/cli.py`, transport/configuration tests.
3. Connect profiles to service construction and prompt composition.
   Files: `pixelpilot/voice_pipeline.py`, localized prompt resources, service tests.
4. Localize tool speech and cover both languages with the fake client.
   Files: `pixelpilot/arcade_tools.py`, localized messages, tool tests.
5. Extend the in-memory speech verifier and add the headless WebRTC verifier.
   Files: `verify_runtime.py`, new verification client and its documentation.
6. Record real-model and listening results; update setup and integration docs.
   Files: `README.md`, `docs/SETUP.md`, `docs/UNITY_CLIENT.md`.

**Acceptance before Unity implementation**

- A request flag of `en` produces English replies with `af_heart`; `fr` produces
  French replies with `ff_siwis`.
- Recognition, response instructions, fixed tool speech, and TTS settings agree
  with the selected language across multiple turns.
- No flag preserves the existing French default; invalid flags fail explicitly.
- Sequential sessions on one server can choose different languages reliably.
- English/French tests cover both ordinary answers and tool success/failure.
- Real WebRTC audio and real-model inference have been exercised, with captured
  transcripts and WAVs reviewed in both languages.
- Existing lifecycle, cleanup, timeout, and tool-correlation checks still pass.
- The documented offer payload is sufficient for the later Unity integration.

After these checks pass, Unity's initial task is to map its setting to `en` or
`fr` and include it in the connection request. If changing language without a
reconnect becomes necessary, add an RTVI settings message and coordinate STT,
prompt, and TTS updates at an idle boundary as a separate change.

**Pipecat references**

- [Kokoro settings and language support](https://docs.pipecat.ai/api-reference/server/services/tts/kokoro)
- [Pipecat 1.12.0 offer-to-runner request forwarding](https://github.com/pipecat-ai/pipecat/blob/v1.12.0/src/pipecat/runner/run.py#L921-L948)
- [Kokoro 1.12.0 implementation](https://github.com/pipecat-ai/pipecat/blob/v1.12.0/src/pipecat/services/kokoro/tts.py)
- [Kokoro voice catalogue](https://huggingface.co/hexgrad/Kokoro-82M/blob/main/VOICES.md)
- [Runtime service settings for a possible later extension](https://docs.pipecat.ai/pipecat/fundamentals/service-settings)
