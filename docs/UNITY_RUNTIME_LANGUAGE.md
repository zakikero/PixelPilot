# Unity context: runtime voice language integration

Use this document as implementation context in the SeaWolf Unity repository.
The agent-side implementation is in PixelPilot; Unity has not been modified.

This handoff was checked against the backend implementation on 2026-11-10. It
is intended to work without the preceding chat history. Paths beginning with
`bot/` or `docs/` are relative to the PixelPilot repository, not the Unity
repository. The next chat should have both repositories available and read
their applicable `AGENTS.md` instructions before editing.

**Start here in the next chat**

Use this prompt, replacing the repository locations if necessary:

> Read `PixelPilot/docs/UNITY_RUNTIME_LANGUAGE.md` and inspect the supplied
> PixelPilot and SeaWolf Unity repositories. Implement the Unity side of the
> existing agent language protocol. Find the game's canonical persisted language
> setting and change event, the WebRTC offer serializer, the ordered `chat`
> channel send/receive code, `bot-ready` handling, and the microphone/push-to-talk
> gate. Send `request_data.language` at connection startup and correlated RTVI
> `set-language` messages when the game setting changes. Handle `get-language`,
> success/error `server-response` messages, pending input suppression, rapid
> changes, retries, and reconnections as specified here. Preserve the existing
> connection-mode UI, endpoint selection, audio playback, pings, cabinet commands,
> and right-grip push-to-talk. Implement and test against the existing backend;
> report separately what was verified with mocks, real STT/TTS, a real Ollama
> model, and an actual headset. The preceding chat is not required context.

**Find the Unity integration points before choosing files**

Unity source has not been inspected as part of this handoff, so exact Unity
class names, file paths, localization package, callback threads, and language
event names must be discovered in the supplied project. Do not invent a
parallel client or assume a particular localization package is installed.
Earlier integration notes refer to `feature/seawolf-pipecat-webrtc`; inspect
the provided branches and working trees rather than switching/resetting them
automatically.

| Find in Unity | Required change |
| --- | --- |
| Existing language settings owner, persistence, and change notification | Derive `en`/`fr` from its stable enum/locale identifier and subscribe to the authoritative change event. Reuse its persistence; do not introduce an independent voice-language setting. |
| WebRTC offer DTO/JSON builder | Add `request_data: {"language": code}` while preserving existing SDP, peer-ID and restart fields. |
| Existing `chat` text sender and receive router | Add the two custom commands and parse correlated `server-response` replies; retain every other message family. |
| Connection lifecycle and `bot-ready` callback | Reconcile the latest desired setting after readiness; invalidate pending work on disconnect. |
| Microphone/push-to-talk/focus/permission gate | Add language synchronization as another condition for transmitting new input. |
| Existing scene/persistent-client ownership and event dispatcher | Keep one coordinator per voice connection, avoid duplicate subscriptions, and update Unity state on the appropriate thread. |

Useful source searches include `api/offer`, `request_data`, `requestData`,
`client-ready`, `bot-ready`, `server-message`, `seawolf-command-result`,
`ping: `, `pipecat-client.json`, and `RTCPeerConnection`, followed by the
game's existing language/locale and grip-input code. Follow references from
the actual settings UI and client instead of relying on filename guesses.

**Goal and current behavior**

Changing the game's language must change the entire voice agent to English or
French on the existing WebRTC connection. The backend updates Whisper recognition
and its spelling hint, the LLM's output-language instruction, Kokoro voice and
synthesis language, tool descriptions, and fixed spoken confirmations together.
Conversation history and loaded models remain in place.

The application setting is authoritative. Spoken requests to switch language do
not change it. Supported wire values are exactly `en` and `fr`; map Unity's enum
or locale to these strings. For example, map English regional locales to `en`
and French regional locales to `fr`. Do not send `English`, `French`, `en-US`,
`fr-CA`, integer enum values, or null as the language flag.
Use a stable language/locale identifier, not translated dropdown labels. If
the setting is still loading, wait for it; if an unsupported locale is possible,
handle it explicitly rather than claiming the agent supports a third language.

| Flag | Whisper | Kokoro voice | Configured synthesis language |
| --- | --- | --- | --- |
| `en` | `en` | `af_heart` | `en-US` |
| `fr` | `fr` | `ff_siwis` | `fr-FR` |

Voice identifiers are server configuration. Unity should send a language, not a
voice ID. The default voice and recognition profiles are in `bot/config.yaml`.

**Existing connection contract**

Keep the existing SmallWebRTC connection and ordered `chat` data channel. Keep
the normal RTVI `client-ready` / `bot-ready` handshake, microphone processing,
audio reception, and `ping: ...` messages. Language messages travel as JSON text
on that same channel. They do not require a new HTTP endpoint, another peer
connection, another data channel, or a second agent instance.

The pinned agent protocol is Pipecat 1.12.0 / RTVI 2.1.0. Existing cabinet
commands and `seawolf-command-result` replies remain unchanged. They must keep
working while a language change is pending, because an old tool action may be
waiting for its cabinet result before it can finish.

The paired server normally listens on port `7860`, with offers at `/api/offer`.
Reuse the existing Unity connection mode and address selection: same-computer
Editor/desktop connections use `http://127.0.0.1:7860/api/offer`; a standalone
Quest uses `http://<laptop-private-IPv4>:7860/api/offer`. `0.0.0.0` is a server
bind address, not a client destination, and Quest's `127.0.0.1` is the headset.
Do not hardcode a particular laptop address or change firewall/WSL/ICE policies
as part of adding the language sender. HTTP reachability does not establish
that WebRTC UDP media is working; retain the established networking setup.

The channel must be open before sending. Send runtime packets through the
existing **text/UTF-8 JSON** path, not the audio stream, a binary custom packet,
or an HTTP POST. Keep the JSON object shape and exact case shown below. Use
the project's existing serializer and DTO style; do not double-encode JSON
into a quoted JSON string. Add new serializable DTO fields where needed rather
than assuming that the existing offer or message DTO already supports them.

For reference, the existing readiness message sent after channel opening is:

```json
{
  "label": "rtvi-ai",
  "type": "client-ready",
  "id": "<unique-handshake-id>",
  "data": {
    "version": "2.1.0",
    "about": {
      "library": "seawolf-unity",
      "library_version": "1.0.0",
      "platform": "unity"
    }
  }
}
```

Reuse the existing handshake rather than sending a second `client-ready` on
each language change. Continue text pings beginning `ping: ` approximately
once per second; the server does not send pong replies. An HTTP success or
completed SDP exchange alone is not voice readiness: preserve the existing
WebRTC/ICE, open-channel, `bot-ready`, and usable-audio checks.

**Initial connection and reconnection**

Send the persisted game language in the existing initial `POST /api/offer`:

```json
{
  "sdp": "<existing complete offer SDP>",
  "type": "offer",
  "pc_id": null,
  "restart_pc": false,
  "request_data": { "language": "fr" }
}
```

Do not make an additional start call for this direct-offer flow. An omitted
language uses the server's CLI/environment/configured default; French is the
built-in default. Invalid startup language ends the voice connection before
model allocation; the runner does not provide a dedicated HTTP 400 for this.

Each new connection should send the current persisted game setting again.
Runtime changes affect only the active session and do not modify the server's
default or another session. Wait for `bot-ready` before sending runtime commands.

Read the game's persisted language before building the offer. If the setting
changes while connecting or before `bot-ready`, retain the latest desired
language locally and send no runtime message yet. After readiness, query the
agent and reconcile that latest setting; the language snapshot in the already
sent offer may now be out of date. If the bot is disconnected, changing the
setting should persist the choice without attempting to send on a closed channel.

**Runtime request: `set-language`**

When the player changes the language setting, send:

```json
{
  "label": "rtvi-ai",
  "type": "client-message",
  "id": "language-change-001",
  "data": {
    "t": "set-language",
    "d": { "language": "en" }
  }
}
```

Use a unique request ID such as `Guid.NewGuid().ToString("N")` for each new
intent. The literal ID above is illustrative. The outer type must be
`client-message`; `set-language` is the inner `data.t` value. The language goes
in `data.d.language`.

Mark voice language as pending locally and prevent new microphone turns until
the result arrives. Do not stop the data channel, ping loop, audio receiver, or
cabinet-command responses. Keep playing the current agent response normally.
If the player is currently speaking, preferably request the change after the
push-to-talk grip is released; cutting off the microphone midway can truncate
their old-language question.

The backend also gates incoming audio as a safeguard. It lets an utterance
already in progress finish, then suppresses new speech while waiting for old
recognition, LLM generation, tool calls, synthesis, and server audio playback.
Suppressed speech is discarded, not buffered or replayed. An utterance that
starts while blocked remains suppressed until its end, even if the change
completes halfway through it. Ask the player to start a fresh utterance after
the pending state clears.
If a client also supports typed input, pause new text submissions too. The
backend suppresses standard incoming text/append/run frames during the change;
control messages and existing downstream tool work continue normally.

**Successful acknowledgement**

The agent replies with an RTVI **`server-response`**, using the same outer ID:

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

Route `server-response` separately from `server-message`, which continues to
carry cabinet commands. Match the ID and `data.t` before interpreting `data.d`.
Only `ok: true` with `status: applied` confirms the language change. The agent
checks the applied service settings after pipeline flush barriers before
sending this response; receiving the request is not enough for a success reply.

There is no separate `language-changed`, `set-language-result`, or unsolicited
language event in this implementation. Match this `server-response` by its
outer `id` and `data.t: "set-language"`. `bot-stopped-speaking` can be useful
for playback state, but does not acknowledge that the settings were applied.

After success, store the confirmed voice language and resume new microphone
turns. No model reload, history reset, or reconnection is needed. For an actual
change, the current response finishes in its old voice before applying the new
profile. A request for the already-active language returns immediately with
`changed: false`; `previous_language` may be absent on this no-op reply.

The acknowledgement describes server-side audio completion. A headset's local
jitter/playback buffer can still hold audio; if Unity maintains its own output
queue, preserve that audio and coordinate with its local completion signal when
strict playback separation is needed. The backend cannot confirm physical
speaker audibility.

**State query: `get-language`**

Use this after `bot-ready`, or to reconcile state after an uncertain response:

```json
{
  "label": "rtvi-ai",
  "type": "client-message",
  "id": "language-query-001",
  "data": { "t": "get-language", "d": {} }
}
```

Example reply while English is active and French is waiting:

```json
{
  "label": "rtvi-ai",
  "type": "server-response",
  "id": "language-query-001",
  "data": {
    "t": "get-language",
    "d": {
      "ok": true,
      "status": "changing",
      "language": "en",
      "tts_voice": "af_heart",
      "tts_language": "en-US",
      "pending_language": "fr"
    }
  }
}
```

With no pending change, `status` is `ready` and `pending_language` is null.
The `language` field describes the confirmed active profile, not a request
still waiting to be applied. Queries do not block behind a pending change.

Treat `status: changing` or non-null `pending_language` as pending even if
`language` already equals the desired value: the query can observe the short
interval between service application and completion of the original response.
Wait for the matching set result or a subsequent ready state before resuming
new input. The `ready` status here describes language coordination, not the
complete WebRTC/audio readiness checks.

**Receiver routing and parser expectations**

| Received message | Routing rule |
| --- | --- |
| `label: rtvi-ai`, `type: server-response`, `data.t: set-language` or `get-language` | Route by outer `id` to the pending language operation/query; read its result from `data.d`. |
| `label: rtvi-ai`, `type: server-message`, `data.t: seawolf-command` | Preserve existing cabinet-command handling. The command ID is `data.id`, not the language response's outer `id`. |
| Other RTVI events such as `bot-ready`, transcripts and speaking events | Preserve the existing handlers. They are not language acknowledgements. |
| Transport `signalling` messages, pings and disconnect notifications | Preserve the separate transport routing; do not treat them as custom language JSON results. |
| `label: pixelpilot`, `type: busy` followed by disconnection | Existing single-session admission rejection. Release the competing browser/client or back off; this differs from runtime `language-change-in-progress`. |

The cabinet reply still uses a `client-message`, for example:

```json
{
  "label": "rtvi-ai",
  "type": "client-message",
  "id": "<unique-message-id>",
  "data": {
    "t": "seawolf-command-result",
    "d": { "id": "<received-command-data.id>", "ok": true, "message": "fait" }
  }
}
```

Do not route that nested cabinet command ID through the language-request map.
In language replies, require the expected label/type, matching active request
ID, matching `data.t`, and a structurally valid `data.d` before changing state.
For success also validate a canonical `language`. Ignore unrelated, stale, or
malformed replies and use the existing logging/error path instead of throwing
from a channel callback. `get-language` replies have no `changed` field;
`previous_language`, `code`, and `message` are optional depending on the result.
`changed: false` is a valid successful no-op, and `pending_language: null` is
normal. Use a parsing model that handles those missing/nullable fields.

Keep pending-operation maps and UI state on one consistent execution context.
Inspect the WebRTC package's actual callback thread behavior; use the project's
existing main-thread dispatcher when needed before touching Unity objects.
Register callbacks once and unregister them on disposal/scene teardown in the
same lifecycle as the existing persistent voice client.

**Errors, retries, and rapid setting changes**

Failures use `server-response`, the original ID and `data.t`, and a `data.d`
object containing `ok: false`, `code`, `reconnect_required`, and the current
language/voice/pending state. Some failures also include a diagnostic `message`.
These are developer-facing protocol fields, not text to send to TTS.

| Code | Meaning and Unity action |
| --- | --- |
| `invalid-language` | Fix the payload/mapping. The active language is unchanged. |
| `unsupported-voice` | The configured target voice is absent from the loaded Kokoro voices file. Fix server configuration. |
| `language-change-in-progress` | Another request is pending. Wait for its result, then send the latest desired setting with a new ID if still different. |
| `request-id-conflict` | An ID was reused with a different target language. Use a new ID for each new intent. |
| `language-change-timeout` | The old turn/startup could not drain within the deadline. No settings were changed; the old profile remains active and input resumes. Retry later with a new ID. |
| `language-change-failed` | Applying or verifying the settings failed. `reconnect_required` is true; the agent closes the uncertain session rather than accepting mixed-language input. Reconnect with the persisted desired language. |

If the connection closes before a failure response reaches Unity, follow the
same reconnect path using the persisted desired setting.

Only one change is pending at a time. If the player selects English, French,
then English rapidly, keep the latest desired value in Unity and serialize
requests. Do not assume the first acknowledgement confirms a newer request.
Ignore stale IDs when updating the current pending UI state.

For a lost response, retry the **same ID and same language**: an in-flight
duplicate waits for the original final response; a completed duplicate replays
its result. The agent remembers the most recent 32 completed set requests per
connection. Do not reuse those IDs for a different language or a fresh intent.
The cached reply describes that original operation; a later change can have
made a different language current, so use `get-language` to reconcile stale state.

The default backend deadline is 120 seconds, configured by
`runtime.language_change_timeout_secs` (maximum 300). It includes finishing
the old turn. Use a client deadline above the configured server value plus
network margin, for example 135 seconds for the default. Keep pings running
throughout. On timeout query the state before deciding whether to retry or
reconnect. A reconnect must resend the current game setting in the offer.

**Suggested Unity state handling**

1. Keep `desiredLanguage`, `confirmedLanguage`, and one pending request ID.
2. On `bot-ready`, query state; reconcile it with the persisted game setting.
3. On a setting change, update `desiredLanguage`; if no request is pending and
   it differs from confirmed state, pause new microphone turns and send it.
4. Continue receiving/playing old audio and responding to cabinet commands.
5. On the matching success, update confirmed state and clear the pending ID.
6. If the latest desired setting still differs, send the next change while
   keeping new speech paused. Otherwise resume new utterances.
7. On failure inspect `reconnect_required`; show or log the reason and reconcile
   state. Do not silently assume the requested language was applied.

Keep the game/UI language and its persistence owned by the existing setting.
Track confirmed *agent* language separately only to coordinate synchronization.
Do not automatically overwrite a newer game setting with an older response.

Compose the microphone gate with existing behavior rather than unconditionally
enabling capture after success. Conceptually:

```text
shouldTransmit = existingShouldTransmit
                 AND voiceLanguageSynchronized
                 AND noLanguageChangePending
```

`existingShouldTransmit` must retain the current grip, connection/readiness,
focus, permission, mute and gameplay conditions. The documented native client
uses the right-controller grip for push-to-talk; release stops transmission.
A language acknowledgement must not enable the microphone when the grip is
released, focus is lost, or the player is muted. Suppress actual outgoing
microphone track/PCM: a `trackStatus` signalling notification alone does not
make this backend discard received audio. Retain existing mute signalling as
well if the client already sends it. Never replay captured input accumulated
during the pending interval on resume.
Use the existing push-to-talk edge/latch mechanism to start a fresh utterance:
if the grip was held through a blocked interval, require release and a fresh
press before recording again, rather than resuming a discarded phrase halfway.

On disconnect, address-mode change, or client disposal: cancel language timers
and pending callbacks, clear confirmed/pending state, and stop transmitting.
Retain the persisted desired setting. Associate callbacks with a connection
generation/token so delayed replies from an old peer cannot alter a new peer's
state. On the next connection include the desired flag in the offer and
reconcile again after `bot-ready`. Avoid duplicate language subscriptions or a
second coordinator when scenes change.

**Backend files and verification**

- `bot/pixelpilot/language_control.py`: message protocol, input gate, idle checks,
  settings updates, acknowledgement verification, deadlines and retry cache.
- `bot/pixelpilot/voice_pipeline.py`: controller lifecycle and pipeline wiring.
- `bot/pixelpilot/services.py`: tracks native recognition, generation and tool work.
- `bot/pixelpilot/localization.py`: validated English/French profile resolution.
- `bot/pixelpilot/prompts.py`: output-language instructions and examples.
- `bot/config.yaml`: voices, spelling hints, default language and deadlines.
- `bot/tests/test_language_control.py`: protocol, barriers, busy states and failures.

The backend implementation and this document are the source of truth. Earlier
startup-only planning notes have been superseded for normal runtime changes.
Before diagnosing Unity packets, ensure the process/image being run contains
`bot/pixelpilot/language_control.py` and its wiring in `voice_pipeline.py`.
Restart the Python server after source changes; rebuild/use the updated image
when testing a container. An older running process or registry `latest` image
does not automatically include changes in this local working tree. A successful
correlated `get-language` response after `bot-ready` is the capability check;
an old agent can ignore the new command while its ordinary voice connection
otherwise appears healthy.

The Unity client also supports ordinary conversation with older agents. During
its initial capability check only, a correlated RTVI `error-response` or three
unanswered five-second queries selects a legacy mode. Push-to-talk becomes
available after any held grip is released, and the status reads "LANGUAGE NOT
SYNCED". No language is treated as confirmed, and no `set-language` requests
are sent; the older agent retains its own language behavior. Reconnect probes
again, and a valid late response to the last query restores synchronization.
Once language support is confirmed, switch/query failures keep the normal input
gate and recovery behavior rather than falling back to legacy conversation.

With the existing dependencies and configured Ollama model available, start
the WebRTC backend from `PixelPilot/bot/`:

```text
uv run bot.py --check
uv run bot.py
```

`--check` validates configuration and Ollama model inventory, not actual model
inference. The checked-in standard recognizer uses CUDA; for a CPU development
machine use `uv run bot.py --profile compact` with the multilingual base model
available. Follow `docs/SETUP.md` for missing dependencies/models and
`docs/DOCKER.md` for container networking. Use the existing deployment/address
configuration when it differs from the paired defaults above.

Before modifying Unity, a running backend can be exercised from `bot/`:

```text
uv run verify_runtime_language.py --languages en fr en
```

This headless client uses a single peer connection, sends each `set-language`
while the previous reply is being spoken, waits for correlated success and a
matching `get-language` state, then sends the next-language question. It saves
per-turn WAV files and `runtime-language-switches.json` under `.speech-eval/`.
Use `--endpoint http://host:port/api/offer` for another server.
Stop/disconnect that test client and any connected browser before connecting
Unity: this backend admits only one active or starting session per process.

Existing startup-only checks remain available as
`verify_webrtc_language.py --language en` and `--language fr`.
For deterministic testing without a real Ollama model, see
[language routing](LANGUAGE_ROUTING.md) and `tests/fixtures/ollama_stub.py`.
Fixture success establishes routing and speech/media plumbing, not a real
model's adherence to language instructions or headset audibility.

The last backend verification on 2026-11-10 ran 141 automated tests (129 passed,
12 optional checks skipped), plus English → French → English on one real
WebRTC connection with cached Whisper/Kokoro models and a deterministic Ollama
fixture. Both changes were requested during the preceding reply and acknowledged
after it stopped; no pipeline errors were reported. The generated WAV/JSON
artifacts under `bot/.speech-eval/` are ignored by Git and may not exist in a
fresh checkout. Real Ollama language adherence and physical headset/human
acceptance remain unverified. Synthetic French input also misrecognized the
English game title; do not mistake that recognition limitation for a packet
routing failure. Detailed evidence is in `docs/LANGUAGE_ROUTING.md`.

**Unity tests to add**

Use the Unity project's existing testing framework and a fake chat sender for
deterministic tests; no extra Unity package is required by the wire protocol.
Cover the following behaviors before the live checks:

- The offer contains the persisted canonical language and the runtime text
  packet has the exact nested `data.t` / `data.d.language` structure.
- A setting change while disconnected is retained; a change after the offer
  but before `bot-ready` is reconciled to the latest desired value on readiness.
- Matching applied replies update confirmed state; a no-op succeeds; unrelated
  IDs, old connection callbacks, malformed data, and speaking/transcript events
  cannot acknowledge a language change.
- `get-language` ready/changing results, busy/error replies, same-ID retries,
  request timeouts, rapid toggles, and reconnect-required failures follow the
  state handling above without parallel set requests or retry loops.
- Language synchronization adds to existing grip/focus/permission/mute checks;
  an acknowledgement while unfocused or with grip released never starts capture.
- New input is not replayed after the pending interval, and an already-held
  grip cannot resume a discarded phrase without a fresh utterance.
- Pings, old reply playback, and `seawolf-command-result` traffic continue while
  language synchronization is pending; their IDs are routed independently.
- Disconnect/reconnect, address changes, component disposal, and scene changes
  cancel old timers/callbacks and do not leave duplicate event subscriptions.

For Unity acceptance, verify English → French → English without reconnecting,
a change during a spoken reply, no lost cabinet results during a pending
change, rapid toggles, repeated IDs, invalid flags, timeout recovery, and a
reconnection that starts in the persisted game language. Listen to both voices
on the actual headset and test game names with human speakers.

When reporting the Unity implementation, list the actual modified Unity files,
how the existing language setting and transport were wired together, which
mocked/live/device checks ran, and any checks that remain blocked by hardware
or model availability. Do not describe a fixture or mock result as real Ollama
or headset validation.
