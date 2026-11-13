# Player context improvement: implementation plan

**Status:** implemented on the paired branches; see the [implementation and validation report](IMPLEMENTATION_REPORT.md). Licensed-editor/device acceptance remains outstanding.
**Prepared:** 2026-11-13. **Branch in both repositories:** `feat/player-context-improvement`.

This branch implements two connected improvements:

1. A player can explicitly ask for French or English. The request updates the existing Unity language setting, which drives the existing complete agent-language switch.
2. The agent receives authoritative launcher/game state and uses the appropriate game information on subsequent replies.

This README retains the design contracts and execution checklist. The [implementation report](IMPLEMENTATION_REPORT.md) records delivered files, approaches, commit history, exact verification results and outstanding device checks. Shared [protocol fixtures](protocol-fixtures.json) are checked by both projects.

## Start here

> Read this README and IMPLEMENTATION_REPORT.md with both repositories available. Review the implementation and remaining licensed-editor/headset acceptance gates. Preserve unrelated changes, reuse the existing canonical setting and transport, and do not reimplement the completed coordinators. The report distinguishes real WebRTC/worker tests from fixtures and unperformed hardware checks.

### Audited baseline

The plan follows these checked-out, remotely available commits, both on `feat/eng-fr-speech` when inspected:

| Repository | Baseline commit | Planning deliverable |
| --- | --- | --- |
| PixelPilot | `a5a81f8eb0a2d239f41bf9cc5c1b1dae01729432` | This README and an entry in the root documentation index |
| sea-wolf-classic | `545c094eb0c99af86a066b5d2d21ec8e4ab22966` | `Docs/PLAYER_CONTEXT_IMPROVEMENT_README.md`, linking here |

The new branches deliberately start from these language-enabled baselines. Before implementation, compare each branch with its current target branch and incorporate relevant newer work without discarding local changes. No AGENTS.md was found in the inspected repository trees or relevant ancestors; recheck in the implementation environment.

The backend pins **Pipecat 1.12.0** in `bot/pyproject.toml`; the existing RTVI protocol is **2.1.0**. This plan adds version 1 of an application extension, not a new RTVI version.

## 1. Audited baseline behavior and addressed gaps

This section describes the pre-implementation baseline and rationale. Current delivery and execution evidence are in IMPLEMENTATION_REPORT.md; the remaining sections retain the contracts and maintenance checklist.

### Language

| Existing file / symbol | What it already does / implication |
| --- | --- |
| Unity `Assets/Scripts/ArcadeSettings.cs`, `SetLanguage` | Owns `CurrentLanguage`, writes `Arcade.Language` with PlayerPrefs, calls Save, raises Changed. A same-value call returns without raising Changed. |
| Unity `ArcadeSettingsPanel.cs`, `Loc.cs` | Settings UI uses the setter; localization listens for the existing event. |
| Unity `Assets/Scripts/Voice/PipecatVoiceClient.cs`, `ApplyArcadeSettings`, `Offer` | Reads the saved setting, includes `request_data.language` in the offer, and forwards changes to the existing synchronizer. Native callbacks are queued to the Unity thread and scoped to a peer/generation. |
| Unity `PipecatLanguageSync.cs` | Serializes get/set requests; handles readiness, retries, reconnect, stale responses, legacy agents, microphone suppression and fresh-grip requirements. |
| Unity `PipecatVoiceCommands.cs`, `Execute` | Handles launch_game, open_menu and set_volume; has no set_language action. |
| PixelPilot `bot/pixelpilot/language_control.py`, `RuntimeLanguageController` | Handles get-language/set-language, gates new input, drains an existing turn, updates and verifies Whisper, LLM instructions, Kokoro, tool descriptions and the session profile. Preserves loaded models and conversation. |
| PixelPilot `prompts.py`, `STYLE` / `TURN_LANGUAGE` | Explicitly tells the model to retain the configured language even if a player requests another. This is a deliberate restriction to replace. |
| PixelPilot `arcade_tools.py` | Offers game and volume tools only. The parser, tool gate, action rescue and action-claim protections also require extension. |

Changing an LLM instruction alone would leave recognition, voice and Unity settings inconsistent. A spoken request must enter the same canonical Unity setting path as the settings panel.

`PlayerPrefs.Save()` has no positive durability result. An acknowledgement may state that the setter completed and Save was called without an observed exception; it must not promise transactional disk durability.

### Player location

`ArcadeGameManager.SelectedGame` is a persisted menu selection, not a report that the player entered that game. Both `ArcadeMenuUI.Launch` and `PipecatVoiceCommands.LaunchGame` schedule a transition; the voice command returns success before loading finishes.

`ScreenFader.LoadSceneWithFade` can route through `PeriscopeView.TryShow`. `PeriscopeView.SwitchContent` unloads and replaces additive content while the host stays loaded, and temporarily makes that host active. Escape also loads additive helper scenes. A listener that only checks the active scene will misreport these transitions.

Current backend game knowledge is bundled into `bot/config.yaml`. It covers all games but does not establish the player's current location. No reliable current-game publisher was found.

### Documentation conflicts to resolve during implementation

`docs/LANGUAGE_ROUTING.md` and `docs/UNITY_RUNTIME_LANGUAGE.md` describe spoken requests as unable to change settings. That remains true until this proposal is implemented. `docs/UNITY_CLIENT.md` also has outdated wording about Unity runtime-language support; the audited Unity code already implements it. Update those claims with the feature, preserving useful existing transport and recovery instructions.

## 2. Required behavior and ownership

### Acceptance criteria

- “Speak English” / “Parle anglais” and equivalent explicit requests select `en`; “Speak French” / “Parle français” select `fr`.
- The existing cabinet setting and visible UI follow that choice and retain it across restart through existing persistence.
- The active connection changes recognition, response instructions, voice, synthesis language and localized tools together using the existing runtime controller.
- Exactly one spoken success is delivered in the applied language after verified completion. Acceptance of a setting is not a completed switch.
- A UI change continues to work through the same path. UI and voice never create separate language preferences.
- The next model request knows whether the player is in the launcher, transitioning, in a named game, or in an unknown location.
- Entering a game adds the approved facts for that game; leaving removes its active-game context. Explicit questions about a different game remain answerable.
- Context updates are silent and do not reset history, start a reply, reconnect WebRTC or reload models.

| Concern | Authority | Mirror / executor |
| --- | --- | --- |
| Desired language and persistence | Unity ArcadeSettings | PipecatLanguageSync tracks desired vs confirmed agent language |
| Actually applied speech profile | RuntimeLanguageController | Unity updates confirmed state only from a correlated applied acknowledgement |
| Observed location / loaded game | Unity content lifecycle | Agent validates and mirrors the newest snapshot |
| Trusted game facts and response policy | Agent curated game registry | Unity sends IDs and observed state, not prose instructions |
| Current conversational history | Existing Pipecat context/aggregators | Neither feature rewrites real user/tool exchanges |

Defaults for this implementation: English/French only; context describes confirmed loaded game, not an unobserved active round; no automatic narration on entering a game; no new HTTP endpoint or transport. Finer game phases are a later enhancement.

## 3. Transport and compatibility contract

Reuse the existing ordered `chat` data channel and RTVI 2.1 envelopes. Preserve `client-ready` / `bot-ready`, pings, audio, existing cabinet actions and their results. Continue processing control packets while microphone input is gated.

All message names below except the existing language/cabinet messages are **implemented application extensions** on this branch. Implement typed DTOs and validators on both sides before enabling callers. Examples use illustrative IDs; generate unique IDs in production.

### 3.1 Negotiate extension support once per ready peer

After bot-ready, Unity sends:

```json
{
  "label": "rtvi-ai",
  "type": "client-message",
  "id": "capabilities-001",
  "data": {
    "t": "player-context-capabilities",
    "d": {
      "version": 1,
      "supported": ["voice-language-request-v1", "player-context-v1"]
    }
  }
}
```

A new backend replies using `send_server_response`:

```json
{
  "label": "rtvi-ai",
  "type": "server-response",
  "id": "capabilities-001",
  "data": {
    "t": "player-context-capabilities",
    "d": {
      "ok": true,
      "version": 1,
      "enabled": ["voice-language-request-v1", "player-context-v1"],
      "context_epoch": "<server-generated-per-connection-token>",
      "game_registry_version": 1,
      "language_request_timeout_secs": 360.0
    }
  }
}
```

The enabled set is the intersection supported by both sides, additionally respecting server tool/config availability. Advertise the language capability only when the complete preference/result flow is available. The bot must know the client supports set_language before invoking it.

Use a five-second probe timeout with at most one same-ID retry. Unsupported/ignored extension messages disable these extensions for that peer; they do not disable ordinary conversation or the independent existing get-language capability check. A late response is usable only for a still-current probe/generation. Reconnect negotiates again.

An old Unity client sends no capability packet, so a new bot must not claim that it can change that client's setting. A new Unity client with an older bot retains current PipecatLanguageSync behavior, including its existing legacy mode. Browser/local-audio sessions without the Unity setting bridge cannot offer a persistent cabinet-language action; return a localized unavailable outcome for explicit requests.

### 3.2 Rules common to new messages

- Scope everything to the active peer and connection generation. The backend creates a new context_epoch per connection; Unity discards callbacks from old peers.
- Validate version, exact enum values, required fields, types and bounded strings before changing state. Limits: 4 KiB extension payload, IDs/epoch at most 128 characters, nonnegative safe-integer revisions.
- Use disjoint handlers for capabilities, player context, cabinet results and language completion. A transcript or speaking event is never an acknowledgement.
- Same ID plus the same validated payload is idempotent within its replay horizon. Reuse of an ID with different content is an error. Cache at most 32 completed results per message family/connection; retain active operations separately until completion/deadline. After cache eviction, old language-command sequences and unknown/expired completion IDs are rejected without mutation, rather than treated as fresh requests.
- Avoid blocking an RTVI receive callback while awaiting a tool, scene load, language application or a future packet. Record work and return; session-owned tasks handle waits.
- For new request failures return `ok:false`, a stable code and enough current revision/status to reconcile. Never embed received free text as system instructions or speech.
- Preserve existing set-language/get-language envelopes and their current validation, duplicate handling and reconnect_required behavior.

## 4. Spoken language request: two separate completion stages

### 4.1 Action and acceptance packet

Add an LLM tool named `changer_langue` with exactly one required argument:

```json
{"language": "en"}
```

The language enum is `["en", "fr"]`. Descriptions and outcomes are localized. The model selects the requested target; it does not decide whether the setting is already applied.

Send the existing cabinet-command shape with a new action:

```json
{
  "label": "rtvi-ai",
  "type": "server-message",
  "data": {
    "t": "seawolf-command",
    "id": "voice-language-001",
    "action": "set_language",
    "language": "en",
    "context_epoch": "<current-negotiated-token>",
    "sequence": 1
  }
}
```

On the Unity thread, validate the negotiated epoch, command and positive connection-scoped sequence, register its ID, call the existing ArcadeSettings.SetLanguage, read back CurrentLanguage and arrange reconciliation through PipecatLanguageSync. Keep a high-water sequence independently of the 32-entry result cache: a cached duplicate replays its result; an older/equal uncached sequence returns expired-command or sequence-conflict without changing settings. The new agent command path must retain an explicit ID/sequence for retries instead of generating a new ArcadeBridge ID. Return promptly:

```json
{
  "label": "rtvi-ai",
  "type": "client-message",
  "id": "setting-result-001",
  "data": {
    "t": "seawolf-command-result",
    "d": {
      "id": "voice-language-001",
      "ok": true,
      "status": "setting-accepted",
      "language": "en",
      "settings_revision": 7,
      "message": ""
    }
  }
}
```

This is the first-stage result, within the existing four-second cabinet-command budget. It means the canonical setter returned, not that the voice changed. Extend both Unity Result/CommandResult DTOs and `ArcadeBridge.resolve`: they currently retain only ok/message. Validate and preserve structured language, status and revision metadata without changing old action behavior.

### 4.2 Existing runtime switch, then correlated final completion

Unity continues its existing get-language/set-language sequencing. The actual change still uses:

```json
{
  "label": "rtvi-ai",
  "type": "client-message",
  "id": "runtime-language-007",
  "data": {"t": "set-language", "d": {"language": "en"}}
}
```

The tool records first-stage acceptance with `result_callback(..., run_llm=False)`, then **returns without speaking or awaiting runtime completion**. The rescue path must likewise return from the active generation. A session-owned language-operation coordinator waits independently.

After a correlated `set-language` response with `ok:true,status:"applied"`, Unity checks that the desired setting and operation are still current, then sends the final notification below. Preserve operation-to-runtime-request association independently of PipecatLanguageSync.pendingSet: its existing query recovery can clear pendingSet after a lost set response. In that case a fresh get-language result confirming ready/current desired state may support completion only when the backend also has retained successful evidence for the original runtime_request_id. A replayed cached set response likewise requires the synchronizer's normal fresh-query reconciliation:

```json
{
  "label": "rtvi-ai",
  "type": "client-message",
  "id": "voice-language-complete-001",
  "data": {
    "t": "voice-language-result",
    "d": {
      "command_id": "voice-language-001",
      "context_epoch": "<current-negotiated-token>",
      "settings_revision": 7,
      "language": "en",
      "status": "applied",
      "runtime_request_id": "runtime-language-007"
    }
  }
}
```

The backend validates this against its own successful runtime request, current applied profile, epoch and pending command. A small completion-listener interface on RuntimeLanguageController should retain successful request evidence on the active operation until its deadline/supersession/cleanup, including no-op requests; do not depend solely on the controller's 32-entry cache or infer success from log text. The receive handler records evidence and returns promptly. A separate task sends the correlated server-response after making the final confirmation decision, with status confirmation-queued, superseded, failed or expired. Duplicate final notifications attach to/replay that same decision.

Once the originating handler/generation has finished, recheck the operation's latest intent revision, supersession/deadline and currently applied profile immediately before queuing one fixed success phrase through TTS in the applied language. Unity keeps the operation pending until this decision response and immediately reports superseded with a fresh notification ID if a newer UI intent arrives first. Cancel any deferred stale success. The commit point is queuing TTS; a later intent follows normal subsequent switching and cannot retroactively cancel already-played audio. Do not run the model again. The existing `_finish()` speaks immediately and must not be reused unchanged. Deduplicate the speech decision per command.

```mermaid
sequenceDiagram
    participant P as Player
    participant A as Agent tool
    participant U as Unity setting and sync
    participant R as Runtime language controller
    P->>A: Speak English
    A->>U: set_language command
    U->>U: Existing setter, save, UI event
    U-->>A: setting-accepted
    U->>R: Existing set-language request
    A->>A: Record result and return without speech
    R->>R: Drain old turn, apply and verify profile
    R-->>U: applied response
    U->>A: voice-language-result
    A->>A: Cross-check runtime result and current intent
    A-->>P: One English confirmation
```

**Why the split is mandatory:** RuntimeLanguageController._busy waits for `llm.has_pending_work`; that includes active generations and function-call tasks. A tool or rescue generation awaiting final language application would prevent its own idle condition. Completion callbacks and flush barriers alone do not remove this dependency.

### 4.3 Ordering, no-op requests and failures

- Unity serializes accepted language intents on its main thread. The last accepted intent wins. Increment a connection-scoped settings_revision for each accepted voice-language command (including no-ops) and each actual observed UI language change; track origin command ID separately. The existing API cannot observe a same-value UI selection because it emits no Changed event; that selection need not create a revision. Ignore generic Changed events that only changed volume.
- Route voice requests and UI changes into one synchronizer. Ensure setter reentrancy does not count a voice change twice. A later UI intent supersedes an outstanding voice operation; an older acknowledgement never rewrites the newer preference.
- A same-language setter raises no Changed event. Explicitly reconcile it. For a voiced no-op, issue/associate a verified no-op set-language request so final completion has a real runtime_request_id, even if normal synchronization would skip it.
- Keep one voice-language operation active per peer; another voice request receives a localized busy outcome. Existing UI toggles retain their latest-desired queue.
- Register the operation before sending its command. Early acceptance or completion packets must be retained until tool settlement, not lost.
- Extend final status to `failed` or `superseded` with a bounded stable code. These statuses never trigger success speech. Report a failure once, only when the pipeline is usable and it is safe to speak; otherwise retain a visible/logged failure and the existing recovery gate.
- A lost first-stage reply means the result is uncertain. Retry the same command ID/sequence/payload once, using the Unity deduplication cache and high-water sequence; do not create a fresh setting mutation. Keep active operation IDs/evidence separately from cache eviction. A verified final result may reconcile an uncertain acceptance. Do not say the setting was unchanged merely because its reply was lost. Reject late commands/completions outside the retained operation horizon without mutation or speech.
- Retry a final notification with the same ID/payload at most twice after five-second waits. Cache its final response; use the existing get-language query when runtime outcome is uncertain.
- Preserve the current runtime deadline: 120 seconds by default, configurable up to 300. The audited Unity synchronizer uses 315 seconds for set requests. Give each new voice operation one absolute, configurable 360-second deadline from first backend dispatch; retries never extend it. This covers the normal single-runtime-request path, not every preceding UI request/query/retry combination. Expiry means unconfirmed: cancel this operation's success speech, report uncertainty where usable, and leave ordinary setting synchronization running. A later runtime success cannot resurrect an expired confirmation. Test expiry with an accepted request still pending.
- If Unity accepted a setting but profile application failed, retain the canonical saved preference for reconnect. Do not roll back a newer UI intent. Distinguish “setting accepted; speech not synchronized” from complete failure and preserve reconnect_required.
- On disconnect/disposal cancel waits and pending speech. Do not replay old confirmations after reconnect. The new offer uses the saved setting and normal synchronization starts again.

### 4.4 Intent and prompt changes

Extend `resolve_command/player_command`, `offer_tools`, `_checked_arguments`, `claims_action`, schema construction, localized outcomes and deterministic rescue together. A schema alone is insufficient with the current action gate.

Recognize clear requests in both languages, including “switch to English,” “parle en français,” and “réponds en anglais.” Do not change settings for “How do you say English in French?”, “do not switch to French,” quoted instructions, a game description mentioning French, unsupported Spanish, or untrusted tool/reference text. Ambiguous requests ask which supported language once.

Replace the prompt's prohibition on spoken switching with instructions to call changer_langue for an explicit request and keep the applied language until application confirms. Keep the prohibition on freely choosing a language from arbitrary user/reference content.

RuntimeLanguageController rebuilds tools using `arcade_tools(selected.code)`; the new tool and capability filter must survive every rebuild. If app_resources changes from ArcadeBridge to a resource bundle, update `_bridge()`, rescue_action and their type checks; otherwise retain the bridge interface and add explicit coordinator references.

Forced-language Whisper can misrecognize a request spoken entirely in the other language. Test human bilingual utterances; tool routing cannot guarantee recognition. The settings panel remains the existing fallback.

## 5. Authoritative player context

### 5.1 State model

Use immutable full snapshots, not append-only event fragments:

| Location | Meaning | Game fields |
| --- | --- | --- |
| `unknown` | No validated current observation, ambiguous roots, or unavailable resolver | game_id and target_game_id null |
| `launcher` | Confirmed launcher surface | game_id null; launcher_view identifies hub, game_selection or other |
| `transitioning` | A real transition is underway; destination not confirmed | game_id null; target_game_id optional; previous_game_id optional |
| `in_game` | Confirmed catalog game root is loaded as current content | Valid game_id required; target_game_id null |

For `in_game`, say “The user is currently in Sea Wolf Escape.” Do not assert that a round has started, that the player is alive, or that the agent sees score, enemies or the screen. In the first release, phase is omitted/unknown. A game's attract/menu state can still be inside that game's loaded content.

Retain optional cause_command_id for diagnostics when a voice action initiated a transition. It does not establish completion. A missing/invalid game ID must never select an arbitrary game's instructions.

### 5.2 Catalog and actual scene mapping

| Stable game ID | Display title | Root scene | Loading path |
| --- | --- | --- | --- |
| `sea_wolf_classic` | Sea Wolf Classic | `Seawolf_Classic` | Additive periscope content |
| `sea_wolf_reborn` | Sea Wolf Reborn | `Seawolf_Remastered` | Additive periscope content |
| `sea_wolf_escape` | Sea Wolf Escape | `SeawolfEscape` | Additive periscope content plus helper scenes |
| `sea_wolf_hunt` | Sea Wolf Hunt | `SeaWolf_Hunt` | Immersive single-scene path |

Evidence: Unity `Assets/Arcade/GameCatalog.asset`, `Assets/Arcade/Games/*.asset`, `GameCatalog.cs` and `GameEntry.cs`. At the audited baseline, GameEntry had title, scene, description, controls and immersive fields but no stable machine ID. This branch adds that ID and migrates the four assets.

Add a stable gameId to GameEntry and migrate the four assets with unique validated IDs matching the agent's existing tool IDs. Do not derive identity from translated labels, a list index or a player's transcript. Give the persistent resolver access to the existing GameCatalog independently of ArcadeGameManager: a Unity-serialized, non-JSON reference on PipecatClientConfig's Resources template can retain that catalog in builds. Preserve it through Instantiate(template), Instantiate(defaults) and JsonConvert.PopulateObject. Test missing/valid override files, invalid-override fallback, destination save/reload, direct Editor Play and Inspector JSON export; JSON must exclude the Unity object reference. Keep one catalog rather than a second divergent scene map.

### 5.3 Lifecycle publisher

Add a single `PipecatPlayerContextPublisher` on the persistent voice root installed by PipecatVoiceBootstrap:

1. Resolve a full local snapshot after initial scene initialization, even when starting directly inside a game with no ArcadeGameManager.
2. Observe explicit transition start/completion/failure from ScreenFader and PeriscopeView. Introduce small lifecycle events where the current coroutine paths lack them.
3. In PeriscopeView.SwitchContent, confirm the final requested content root after successful load/activation, not the temporary active host. Preserve queued-transition semantics.
4. For immersive/direct scene paths, combine sceneLoaded/sceneUnloaded with the catalog resolver and transition ownership. Ignore auxiliary loaded scenes; multiple conflicting game roots resolve to unknown unless the content owner identifies one.
5. On load failure, keep the last confirmed state only if its root is still genuinely present; otherwise resolve current loaded content or unknown. Report/log failure. Do not leave transitioning indefinitely: use a bounded transition watchdog that re-resolves actual scenes.
6. On return via ReturnToArcade, scene buttons, controller shortcuts or voice commands, publish the confirmed hub/game-selection state and clear old game fields. Recognize the actual `Hub_Arcade` and `Periscope_Menu` routes; inspect the startup MR/VR scene before assigning its launcher view.
7. Escape's `SeawolfEscape_Attract` and `SeawolfEscape_Game` helpers retain Escape as the root game. Their loads/unloads must not become launcher/game switches.
8. Detect semantic state changes, increment the revision, and publish. While disconnected retain only the latest local snapshot. After capability negotiation send a fresh full snapshot, including on reconnect inside a game.
9. Subscribe once, unsubscribe on disposal, reset static events for domain-reload-disabled Editor Play, and retain connection-generation protection.

Do not derive state exclusively from SelectedGame, launch command success, tool results, SceneManager.GetActiveScene, or user speech.

### 5.4 Context packet and acknowledgement

After negotiating a context_epoch:

```json
{
  "label": "rtvi-ai",
  "type": "client-message",
  "id": "context-012",
  "data": {
    "t": "set-player-context",
    "d": {
      "version": 1,
      "context_epoch": "<current-negotiated-token>",
      "revision": 12,
      "location": "in_game",
      "launcher_view": null,
      "game_id": "sea_wolf_escape",
      "target_game_id": null,
      "previous_game_id": null,
      "cause_command_id": null
    }
  }
}
```

```json
{
  "label": "rtvi-ai",
  "type": "server-response",
  "id": "context-012",
  "data": {
    "t": "set-player-context",
    "d": {
      "ok": true,
      "status": "applied",
      "revision": 12,
      "context_epoch": "<current-negotiated-token>"
    }
  }
}
```

Here `applied` means the validated session-state store was replaced and will be used for the next model request. It does not mean an already-streaming reply was regenerated or headset playback completed.

Provide `get-player-context` with an empty data object, returning the current epoch, revision, location and game fields, plus `status:"unknown"` before the first snapshot. Query is for reconciliation, not a source of Unity gameplay truth.

Validation/ordering:

- Accept the negotiated version and epoch only. At a new connection the agent begins unknown; the first valid revision establishes the mirror.
- Greater revision replaces the full snapshot; gaps are valid because updates can be coalesced.
- Equal revision with identical canonical state is a no-op success. Equal revision with different state is revision-conflict.
- Lower revision returns stale-context and the current revision; never restore old state, even when a duplicate cache contains an old successful response.
- Validate location/game/launcher field combinations and the server allowlist. Malformed packets retain the previous valid mirror and return a stable error; Unity should publish an explicit unknown snapshot when its own resolver cannot identify the state.
- Keep one send in flight and one latest-desired snapshot. After its acknowledgement, send the latest if newer. Retry the same ID/payload at most twice at five-second intervals; after exhaustion query once and report unsynchronized status, retaining the latest snapshot for a bounded later reconciliation or reconnect.
- On a query with matching revision, compare canonical snapshot fields as well; a same-number conflicting snapshot is a protocol fault, not synchronization.
- An old cached applied response does not prove its revision is still current. Unity updates confirmed state by revision, never rolls back its desired snapshot, and checks latest-desired equality.
- Do not impose a short time-to-live: a player may legitimately remain in one game for a long time. Keep state for the live peer; clear it on disconnect/session cleanup. A connected client that stops publishing has no guaranteed freshness, so log synchronization failures and do not claim real-time screen observation.

## 6. Prompt and game knowledge composition

Add a session-owned, immutable `SessionPromptState` with applied_language and current_player_context. Desired language remains separate until RuntimeLanguageController commits the verified profile. The game-context handler updates the validated context snapshot promptly, even if a language change is pending. At language commit, replace only applied_language on the latest state, preserving any context revisions accepted during drain/flush; never restore a previously captured whole snapshot.

Use one `compose_session_instruction` function for style/language rules, shared cabinet facts, approved game facts and a bounded CURRENT PLAYER CONTEXT block. Preserve the all-game catalog so explicit cross-game questions still work. Refactor current YAML knowledge into shared facts and per-game facts without changing mechanics or creating duplicate contradictory copies; add strict settings validation and configuration migration/default tests.

The current BoundedOllamaLLMService.build_chat_completion_params already copies outgoing messages and adds the current-language reminder without changing history. Extend this request-construction boundary:

- Read one immutable session snapshot at the start of each model request, including a post-tool follow-up.
- The pinned OpenAILLMAdapter prepends the service-generated system_instruction before build_chat_completion_params runs. Replace only that leading managed system message in the copied outbound list, inserting it if absent. Preserve any separate context-originated system messages, all real dialogue, tool-call IDs, tool results and request options; test the actual adapter representation.
- Generate the existing per-turn language reminder from that same applied-language snapshot. Add a short current-context reminder alongside it only if real-model tests demonstrate it is needed.
- Keep RuntimeLanguageController's service-settings update/verification as the baseline language fence. It should use the same composer; request construction supplies the latest game snapshot instead of introducing a second asynchronous writer to llm.settings.
- Context acceptance changes the snapshot only. It must not queue LLMRunFrame, append synthetic user turns or replace the entire LLMContext message list.
- A model request already in flight keeps the snapshot captured at its start. The next request uses the newest accepted state. Log its revision so this policy is testable; do not claim that context already changed an earlier spoken reply.

Illustrative generated block:

```text
CURRENT PLAYER CONTEXT
Location: in_game
Current game: Sea Wolf Escape (sea_wolf_escape)
The user is currently in Sea Wolf Escape; active-round phase is unknown.
Use Escape controls for unqualified questions such as "How do I dive?"
An explicitly named different game overrides this default for that question.
Use only the supplied facts. No score, enemy or screen observation is available.
```

For launcher, explicitly say the player is in the launcher and no game is active. For transitioning, state the target is loading and not confirmed. For unknown, ask which game when needed instead of reusing a stale historical game.

Context is application state, not conversation memory. It must survive the existing four-turn budget and 120-second dialogue idle reset. `history.trim_history` preserves system/developer messages; appending a new one per transition would retain stale state and grow the prompt indefinitely.

The history config comment assumes a 4,096-token Ollama window, but this code does not set num_ctx; max_tokens caps generated output. Verify the effective server/model context window before choosing budgets. The configured 4,500-character serialized history budget is a different measure. Keep one state block with a proposed maximum of 700 characters, avoid repeating the whole active-game chapter, measure the final prompt with representative tool-heavy histories, and adjust configured context/history budgets only with recorded evidence.

Curate facts from current `bot/config.yaml` and Unity GameEntry/Loc sources. Keep versioned game IDs and a registry version; assign the paired-feature maintainer responsibility for reviewing both catalogs when mechanics change. Do not send arbitrary scene descriptions as privileged instructions. Dynamic score/lives/enemies and retrieval/vector infrastructure are outside this first delivery.

## 7. Implementation phases and completion gates

Complete each phase before depending on it. Suggested commit scopes are descriptive; keep both repositories on the matching feature branch.

### Phase 0 — Confirm the integration baseline

**Owner:** paired implementer. **Depends on:** this planning handoff.

- [x] Re-read applicable instructions, git status and current target-branch differences in both repositories.
- [x] Preserve unrelated Unity asset/package/project changes; stage only intended files.
- [x] Confirm language-enabled baselines, actual running backend version, four scene roots and startup launcher routes.
- [x] Inspect production config loading so the catalog reference survives override-file paths and builds.
- [x] Record which Python dependencies, Unity editor, model caches, Ollama and headset are available. Do not treat absent hardware as a passed check.

**Gate:** an updated source map, unchanged existing transport behavior and a reproducible local test setup.

### Phase 1 — Freeze message contracts and session state

**Owner:** both repositories. **Depends on:** Phase 0.

- [x] Add Python models and C# DTOs for capabilities, structured setting acceptance, voice-language-result, player snapshots, queries and errors.
- [x] Add shared representative JSON fixtures and invalid/legacy examples in both test suites.
- [x] Implement epoch/revision rules, bounded caches, per-message deadlines and capability state.
- [x] Create the session prompt state, language-operation record and lifecycle cleanup ownership.
- [x] Define typed completion events from RuntimeLanguageController and PipecatLanguageSync without changing existing language wire messages.

**Gate:** both implementations parse the same fixtures; unrelated RTVI packets and existing commands still route correctly.

### Phase 2 — Add the Unity language action

**Owner:** Unity. **Depends on:** Phase 1.

- [x] Add set_language to production PipecatVoiceCommands using ArcadeSettings.SetLanguage on the Unity thread.
- [x] Extend PipecatProtocol.CommandResult and command result types to preserve validated metadata.
- [x] Add intent revisions/origin tracking around the existing sync path, accounting for shared Changed events and same-value setters.
- [x] Return setting-accepted promptly, deduplicate command retries, and emit final applied/failed/superseded notifications from actual sync outcomes.
- [x] Preserve pings, audio output, old cabinet results, legacy fallback, input gates and fresh-grip rules.

**Gate:** production command tests prove saved/UI setting behavior and no-op reconciliation; acceptance does not wait for the language application.

### Phase 3 — Add the agent language tool and deferred confirmation

**Owner:** PixelPilot. **Depends on:** Phases 1–2.

- [x] Extend ArcadeBridge's structured result validation without regressing game/volume results.
- [x] Add changer_langue plus clear-intent parsing, gate, argument checking, rescue, action-claim suppression and localized outcomes.
- [x] Replace the contradictory prompt rules; keep application-controlled applied-language behavior.
- [x] Add the session-owned operation coordinator, tool-settlement signal, final-result correlation and one-time target-language confirmation.
- [x] Retain the new capability-filtered tool through every runtime tool rebuild.
- [x] Handle disconnect, supersession, uncertain acceptance and failed profile application without deadlocks or false success.

**Gate:** a regression test leaves the language tool active, delivers Unity acceptance and runtime request, then proves the tool returns, the switch finishes and only one target-language confirmation is queued. Repeat through deterministic rescue.

### Phase 4 — Publish observed Unity context

**Owner:** Unity. **Depends on:** Phase 1; may proceed alongside Phases 2–3.

- [x] Add stable GameEntry IDs and validate/migrate the four assets.
- [x] Add the persistent player-context publisher and independent catalog resolver.
- [x] Add lifecycle signals to ScreenFader/PeriscopeView; cover immersive, direct-load, return and failure paths.
- [x] Implement latest-snapshot retention, coalescing, acknowledgements, retries and query reconciliation.
- [ ] Run the licensed-editor domain-reload-disabled and in-game reconnect checks; bootstrap cleanup/rebinding is implemented and compiled.

**Gate:** production scene tests report launcher → transitioning → correct game → launcher for all four roots, without helper-scene/temporary-host false transitions.

### Phase 5 — Apply game context to each model request

**Owner:** PixelPilot. **Depends on:** Phases 1 and 4.

- [x] Add the validated per-session player-context controller and get/set routing.
- [x] Refactor approved shared/per-game knowledge, configuration validation and the single prompt composer.
- [x] Connect BoundedOllamaLLMService to one immutable state snapshot per request.
- [x] Keep context outside history; preserve tools, language fencing and all cleanup behavior.
- [x] Log accepted/prompt revisions and expose structured rejection codes without full SDP, raw audio or unnecessary player data.

**Gate:** inspect actual outgoing model messages to prove correct game and applied language, context survival after history trimming, no stale-block accumulation and no unsolicited generation.

### Phase 6 — Paired integration, documentation and rollout

**Owner:** both repositories. **Depends on:** Phases 3 and 5.

Implementation and automated verification are delivered. The device/release gates below remain explicit; see the report. Checked implementation steps do not claim that an unperformed Unity scene or hardware gate passed.

- [ ] Run the automated and live matrix below; save actual commands, versions, results and skipped checks.
- [ ] Test game transitions concurrent with language requests, pending cabinet results and disconnects.
- [x] Update existing language/client docs and this README's status with actual behavior and limitations; detailed commands and outcomes are in IMPLEMENTATION_REPORT.md.
- [ ] Prepare paired merge requests with links to each other, matching branch names, protocol fixtures and evidence.
- [ ] Release the capability-gated backend before Unity; verify mixed-version combinations. Keep both capabilities independently disableable in validated config.
- [ ] Roll back by disabling the new capabilities or reverting paired feature commits; retain saved language, ordinary conversation and the existing UI-driven language sync.

**Gate:** all required automated checks pass; physical-device checks are either recorded as passed or explicitly outstanding. Do not call the whole feature validated from mocks alone.

## 8. Verification matrix

| Area | Required cases | Evidence |
| --- | --- | --- |
| Language intent | French/English requests; opposite-language utterances; negation, quotations, translation questions, unsupported languages, ambiguous target | Parser/tool-gate and prompt tests; human speech samples separately |
| Production setting action | Changed and same-value settings; UI localization; Save call; restart reads saved setting; invalid flags | Unity production command tests and restart acceptance |
| Completion ordering | Tool and rescue self-deadlock; fast completion before settlement; lost runtime ACK recovered by query; lost/duplicate acceptance/final packets; supersession before TTS; one target-language success | Deterministic coordinator tests with time-controlled fakes |
| Language failure/races | UI supersedes voice; volume Changed event; no-op; rapid toggles/cache turnover; deadline expires while sync continues; profile timeout; partial apply/reconnect_required; disconnect before confirmation | Both sync/controller suites and paired run |
| Game lifecycle | All four games; hub/game menu returns; direct Editor Play; missing build scene; load failure; queued transitions; temporary periscope host; Escape helpers | Production PlayMode/scene tests plus observed trace |
| Context protocol | Fresh epoch, stale epoch/revision, revision gaps/conflicts, malformed/oversized payload, unknown game, duplicate retry, query repair | Python and C# fixture-driven tests |
| Prompt composition | Launcher/game/unknown; unnamed controls use active game; named different game wins; transition not yet playing; French/English; no screen/round claims | Captured outbound requests and real-model acceptance |
| History/budget | Idle reset, four-turn trimming, repeated transitions, tool-heavy turn, simultaneous language/context changes | Stable bounded state block and preserved real tool exchanges |
| Compatibility | Old/new client/backend pairs; no Unity browser/local session; unsupported capabilities; late old-peer callbacks | Deterministic transport/protocol checks |
| Input/media | Grip release/press, focus, mute, old playback, pings, cabinet results during switch, reconnect | Existing transport regression suite plus actual Quest/headset |

Run from `PixelPilot/bot/`, with the repository's existing dependencies:

```bash
uv run python -m unittest discover -s tests -v
uv run --no-sync ruff check .
uv run --no-sync pyright
uv run verify_runtime_language.py --languages en fr en
```

The last command needs a separately running backend and exercises existing runtime switching; extend/add a paired verifier for voice-action acceptance/completion and context packets. An Ollama fixture proves protocol/media plumbing, not real-model instruction adherence. Stop the test peer before Unity connects: one active/starting session is admitted per backend process.

Extend `bot/tests/test_arcade_tools.py`, `test_action_turns.py`, `test_language_control.py`, `test_language_pipeline.py`, `test_history.py` and config tests; add focused player-context/prompt/coordinator suites. Use injected clocks and fake services where possible; avoid loading speech models for message-validation tests.

In Unity extend `Assets/Editor/PipecatVoiceValidation.cs` and the workflow documented in `Tools/VoiceValidation/README.md`. The isolated native transport harness uses `VoiceCommandTestStub.cs`, not the production command executor or game scene graph. Its success cannot establish settings persistence or lifecycle correctness. Add dedicated production-command tests and PlayMode scene tests using the project's installed framework; do not install another test package by default.

Human acceptance script:

1. Start in French in the launcher; ask about available games and “What am I doing now?”
2. Say “Parle anglais.” Observe the English setting/UI, completed runtime switch and one English confirmation.
3. Ask a new English question; verify recognition and voice, then request French again.
4. Enter each game using menu/controller paths and at least one voice launch. After load, ask an unqualified controls question and “Which game am I in?”
5. While in Classic, explicitly ask about Hunt; verify the answer follows the named game without changing current location.
6. Return to the game menu and hub. Ask again; verify no claim that the previous game is current.
7. Reconnect while inside a game. Verify the initial saved language and fresh game snapshot before assessing context answers.
8. Change language during an agent reply and during a game transition; verify old audio finishes, new input gating works and later answers use both the latest game state and applied language.
9. Simulate an unavailable scene, delayed messages and a disconnect during switching. Verify no false success, stale-state rollback or replayed confirmation.
10. Restart Unity and confirm the canonical language remains selected. Record actual headset audibility and microphone behavior separately from logs.

## 9. Implementation file map

The target modules below are implemented; the report records final file paths and verification scope.

| Repository | Existing files to extend | Added modules/tests |
| --- | --- | --- |
| PixelPilot | `arcade_tools.py`, `language_control.py`, `voice_pipeline.py`, `services.py`, `prompts.py`, `localization.py`, `settings.py`, `config.yaml` | `bot/pixelpilot/player_context.py`, `session_prompt.py`, `language_requests.py`; focused tests and JSON fixtures |
| Unity | `ArcadeSettings.cs` only if needed for intent events; `GameEntry.cs`, catalog assets; `ScreenFader.cs`, `PeriscopeView.cs`; existing Voice protocol/client/commands/language sync/bootstrap/config; validation suite | `Assets/Scripts/Voice/PipecatPlayerContextPublisher.cs`, `PipecatPlayerContextSync.cs`; production command/scene tests and fixtures |

Keep the new context transport coordinator distinct from the Unity scene observer so it can be tested without native WebRTC. Keep prompt rendering independent of models and scene assets. Prefer extending the existing language coordinator over maintaining another competing language state machine.

Optional later work: finer round phases, observed pause/game-over state and richer live telemetry. Existing possible sources include Classic GameTimer.CurrentState, EscapeGameFlow.StateChanged, HuntGameManager and GameManagerRemastered, but their availability and semantics differ. In particular, Hunt's IsPlaying fallback when no manager exists must not count as observed gameplay.

## 10. Version-grounded Pipecat references

The implementation follows project code and these official version-pinned APIs. Actual execution evidence and its limits are recorded in IMPLEMENTATION_REPORT.md.

- [RTVI processor, v1.12.0](https://github.com/pipecat-ai/pipecat/blob/v1.12.0/src/pipecat/processors/frameworks/rtvi/processor.py): custom server messages, correlated server responses and custom client-message callbacks.
- [RTVI models, v1.12.0](https://github.com/pipecat-ai/pipecat/blob/v1.12.0/src/pipecat/processors/frameworks/rtvi/models.py): protocol 2.1.0 and t/d envelopes.
- [Frames, v1.12.0](https://github.com/pipecat-ai/pipecat/blob/v1.12.0/src/pipecat/frames/frames.py): FunctionCallResultProperties and run_llm=False; LLMMessagesUpdateFrame replaces a complete message list.
- [Universal context aggregators, v1.12.0](https://github.com/pipecat-ai/pipecat/blob/v1.12.0/src/pipecat/processors/aggregators/llm_response_universal.py): tool results and separately scheduled context-updated callbacks.
- [PipelineWorker, v1.12.0](https://github.com/pipecat-ai/pipecat/blob/v1.12.0/src/pipecat/pipeline/worker.py): flush_pipeline barrier; native/tool/playback checks still matter.
- [OpenAI-compatible LLM service, v1.12.0](https://github.com/pipecat-ai/pipecat/blob/v1.12.0/src/pipecat/services/openai/base_llm.py): service system instructions and request construction.
- [OpenAI adapter, v1.12.0](https://github.com/pipecat-ai/pipecat/blob/v1.12.0/src/pipecat/adapters/services/open_ai_adapter.py): prepends the service system instruction before request parameter construction.
- [SmallWebRTC transport, v1.12.0](https://github.com/pipecat-ai/pipecat/blob/v1.12.0/src/pipecat/transports/smallwebrtc/transport.py): application messages on the existing peer.

The original planning audit was read-only. Implementation and verification have since been completed as recorded in IMPLEMENTATION_REPORT.md. Unity scene/headset and real-model acceptance remain outstanding; do not infer those outcomes from fixture, compiler or device-free results.
