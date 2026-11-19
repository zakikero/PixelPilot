# Unity runtime voice language protocol

The Unity cabinet setting supplies the desired voice language. The
`PipecatVoiceClient` and `PipecatLanguageSync` components reconcile that
setting with the agent over the same ordered `chat` data channel used
for [RTVI readiness and cabinet actions](UNITY_CLIENT.md#native-protocol-contract).

Use the exact codes `en` and `fr`. A profile selects Whisper recognition
and spelling hints, Ollama response instructions, Kokoro voice and synthesis
language, and localized tool descriptions and confirmations. For negotiated
spoken language changes, see [the voice action protocol](PLAYER_CONTEXT_IMPROVEMENT/README.md#complete-a-spoken-language-request).

## Start and reconcile

Include the persisted language in the initial `POST /api/offer` body:

```json
{
  "sdp": "<complete offer SDP>",
  "type": "offer",
  "pc_id": null,
  "restart_pc": false,
  "request_data": {"language": "fr"}
}
```

A missing flag uses the bot's default. An invalid flag closes the peer before
model allocation. For later setting changes, retain the latest desired
language locally and send runtime commands after `bot-ready`. Query the
runtime state on readiness and reconcile changes made while connecting.

## Request a change

```json
{
  "label": "rtvi-ai",
  "type": "client-message",
  "id": "language-change-001",
  "data": {
    "t": "set-language",
    "d": {"language": "en"}
  }
}
```

Use a unique ID for each new intent. Pause new microphone and typed turns
while the switch is pending. Keep pings, reply playback, and cabinet
command results running. The agent lets an existing utterance finish,
drains recognition, tools, generation, synthesis, and server playback, then
applies and checks the new profile. Speech begun while blocked is discarded.

A successful response uses the original ID and `data.t`:

```json
{
  "label": "rtvi-ai",
  "type": "server-response",
  "id": "language-change-001",
  "data": {
    "t": "set-language",
    "d": {
      "ok": true,
      "status": "applied",
      "changed": true,
      "previous_language": "fr",
      "language": "en",
      "tts_voice": "af_heart",
      "tts_language": "en-US",
      "pending_language": null
    }
  }
}
```

Match the ID, the message type, and `data.t` before updating confirmed
state. A request for the active language succeeds with `changed: false` and
can omit `previous_language`. The agent keeps the connection, loaded models,
and conversation history. A headset's local playback buffer can still hold
audio when the agent sends the acknowledgement.

## Query state

```json
{
  "label": "rtvi-ai",
  "type": "client-message",
  "id": "language-query-001",
  "data": {"t": "get-language", "d": {}}
}
```

A correlated reply contains `ok: true`, `status`, `language`, `tts_voice`,
`tts_language`, and `pending_language` in `data.d`. `status: "ready"` means
the active profile is confirmed and `pending_language` is null. When the
status is `"changing"`, wait for the matching applied result or query again.

## Handle failures and retries

Failure replies include `ok: false`, `code`, `reconnect_required`, and
the current profile state. Some replies include diagnostic `message` text.

| Code | Meaning |
| --- | --- |
| `invalid-language` | The request lacks a supported language code. |
| `unsupported-voice` | The configured voice is absent from Kokoro's loaded voices. |
| `language-change-in-progress` | Another switch is pending. Wait and reconcile the latest desired setting. |
| `request-id-conflict` | The same request ID was used with a different language. |
| `language-change-timeout` | The old turn did not drain before the deadline. The old profile remains active. |
| `language-change-failed` | Settings could not be applied or verified. Reconnect with the saved setting. |

Only one change can be pending. Retry an unacknowledged request with the same
ID and language. The agent retains the 32 most recent completed results.
Use a fresh ID for a new intent and query state if a reply may describe an
older operation. The default server deadline is 120 seconds, configurable
through `runtime.language_change_timeout_secs` up to 300 seconds.

Resume microphone capture only when readiness, focus, permissions, mute,
and grip state permit it. Require a fresh grip press after an utterance
was blocked. When a peer disconnects, discard its pending operations and
start the next connection with the persisted cabinet setting. Legacy
conversation fallback applies only during the initial language support
probe of an older backend.

## Verify

Run `uv run verify_runtime_language.py --languages en fr en` from
`bot/` against a running backend. The script submits switches during
spoken replies on one WebRTC connection, checks the correlated results,
and writes WAV files and JSON under `.speech-eval/`. See
[standalone language verification](LANGUAGE_ROUTING.md#verification) for
fixture commands.

On the cabinet, exercise settings changes and spoken requests in both
languages, including a switch during a reply, rapid toggles, and reconnect.
Check that the saved language matches the next reply and that grip release
and focus loss stop capture.
