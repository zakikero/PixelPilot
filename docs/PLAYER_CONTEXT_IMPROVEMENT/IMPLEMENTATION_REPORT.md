# Player context improvement: implementation report

**Delivered:** 2026-11-13. **Branch in both repositories:** `feat/player-context-improvement`.

Both requested features are implemented: explicit French/English requests update Unity's existing language preference and its full voice-agent profile, and Unity publishes observed launcher/game context for subsequent agent replies. The work is split into focused protocol, context, language, hardening, verification and documentation commits.

Code delivery is complete. Automated checks and a live WebRTC control-flow test passed. Unity's installed editor has no active licence, so actual scene execution, production PlayerPrefs acceptance and headset checks remain unverified. No deployment or merge into main is included.

## What changed and why

### Spoken language changes use the existing setting

The agent now exposes `changer_langue` on clients that negotiate support. Clear requests such as “Speak English,” “Parle français,” “Peux-tu me parler anglais ?” and “In English please” select `en` or `fr`. An ambiguous request asks for a supported language, and a subsequent language choice is recognized. Negation, quotations and translation questions do not change settings. Unsupported requests receive an English/French choice.

Unity executes the new `set_language` cabinet action through `ArcadeSettings.SetLanguage`. This retains the existing PlayerPrefs key, localization event and settings-panel behavior. The agent does not create a separate voice-language preference.

The current prompt previously instructed the agent to ignore spoken language requests. That instruction now directs explicit requests through the action while retaining the actually applied language until the switch succeeds.

The setting action has two stages:

1. Unity validates the command, calls the canonical setter and returns `setting-accepted` promptly.
2. Existing `PipecatLanguageSync` sends `set-language`; `RuntimeLanguageController` drains the preceding turn and verifies recognition, response instructions, voice, synthesis language and tools.
3. Unity reports the original runtime request ID in `voice-language-result`.
4. The backend cross-checks retained runtime evidence, waits for the originating tool/generation to finish and queues one fixed confirmation in the applied language.

This split prevents a self-deadlock: the runtime controller waits for active tools/generation to finish, so the language tool cannot wait inside that same task for the switch to complete. The real Pipecat-worker regression and live WebRTC test exercise that ordering.

Same-language requests obtain a real no-op runtime result. Lost acknowledgements can be reconciled through the existing query path without losing the originating runtime ID. A newer UI language intent supersedes deferred confirmation; old replies never overwrite the desired setting. Command sequences retain a high-water mark after cached results expire, preventing an old command from repeating a setting mutation.

An accepted setting is not a promise of durable storage: `PlayerPrefs.Save()` provides no positive durability result. The production path uses the existing setter and reports completion only after it returns.

### Player context comes from loaded content

Unity now publishes full snapshots with:

| Location | Meaning |
| --- | --- |
| `launcher` | Confirmed hub or game-selection menu; no active game |
| `transitioning` | A content transition is underway; target is not confirmed |
| `in_game` | A catalog game root is confirmed as current loaded content |
| `unknown` | No valid current observation or ambiguous roots |

Game IDs are stable and shared with the agent's existing catalog:

| Game ID | Root scene |
| --- | --- |
| `sea_wolf_classic` | `Seawolf_Classic` |
| `sea_wolf_reborn` | `Seawolf_Remastered` |
| `sea_wolf_escape` | `SeawolfEscape` |
| `sea_wolf_hunt` | `SeaWolf_Hunt` |

`ScreenFader` and `PeriscopeView` now signal transition ownership and completion. The persistent publisher resolves actual loaded roots, handles direct scene startup, ignores Escape helper scenes and avoids identifying the temporary active periscope host as the launcher. A bounded watchdog re-resolves observed scenes after a stalled transition.

The publisher is installed once on the existing voice root and rebinds its subscriptions during bootstrap, including domain-reload-disabled reuse. A small Resources asset retains a reference to the existing GameCatalog; it does not duplicate the scene map or require ArcadeGameManager to exist. The user's already-modified PipecatClientConfig asset was left outside the feature commits.

“In game” means the game root is loaded. It does not assert that an active round has started, or that the agent can see enemies, score, lives or the screen. Those finer phases were outside the first-delivery scope.

### Prompt context is bounded and survives conversation trimming

Approved game facts were split into validated `game_knowledge` entries in `bot/config.yaml`. The loader composes the shared all-game reference once, preserving existing knowledge and compatibility with older configurations that keep their facts in the original system instruction.

A session-owned immutable snapshot holds the applied language and current player context. Each outbound model request renders one current-state block from that snapshot. Context updates do not append synthetic user/system messages, trigger a reply or erase real dialogue/tool exchanges.

A language commit updates only the language field on the latest snapshot, preserving game changes received during drain/flush. The request builder replaces the service-owned leading system instruction while retaining independent context messages and all real tool-call IDs/results.

An unqualified controls question defaults to the reported current game. An explicitly named different game takes precedence for that question. On return to the launcher the old game's active context disappears. Current state survives the existing conversation idle reset and history budget.

The compact state block is tested below 700 characters. The configuration's old 4,096-token window was only a comment, not an enforced Ollama setting; this feature does not silently change model/history limits. Effective real-model context capacity still needs deployment-specific validation.

### The transport and existing controls are preserved

The implementation uses the existing ordered WebRTC `chat` channel and RTVI 2.1 envelopes. It adds:

- `player-context-capabilities` negotiation.
- `set-player-context` and `get-player-context`.
- The `set_language` cabinet action and structured acceptance fields.
- `voice-language-result` with a correlated final decision.

Each ready peer receives a new epoch. Context revisions reject stale state, allow coalescing gaps and detect conflicts. Payloads, identifiers, enums and revisions are bounded and validated. Shared JSON fixtures are checked by both languages.

The default absolute voice-operation deadline is 360 seconds, configurable through `player_context.language_request_timeout_secs` and advertised to Unity. Retries do not extend it. Expiry cancels that operation's success speech while ordinary saved-setting synchronization may continue.

Negotiation and context replication do not add microphone gating. Existing language synchronization, right-grip behavior, fresh-press requirements, playback, pings and cabinet-result routing remain in place. An upstream grip-state property used by the listening indicator was retained and aligned with current main to avoid duplicate definitions during integration.

Older clients do not receive an unsupported persistent-language action. Older agents retain the existing independent language probe/legacy behavior; extension negotiation is bounded and does not prevent ordinary conversation. Browser/local-audio sessions without the Unity bridge return an unavailable setting-action outcome.

## Implementation map

| Repository | Main files |
| --- | --- |
| PixelPilot protocol/state | `bot/pixelpilot/player_context.py`, `session_prompt.py` |
| PixelPilot language action | `language_requests.py`, `arcade_tools.py`, `language_control.py`, `localization.py`, `prompts.py` |
| PixelPilot pipeline/config | `voice_pipeline.py`, `services.py`, `settings.py`, `bot/config.yaml` |
| Unity protocol/coordinators | `Assets/Scripts/Voice/PipecatPlayerContextSync.cs`, `PipecatVoiceLanguageRequests.cs`, existing Protocol/LanguageSync/VoiceClient |
| Unity scene observation | `PipecatPlayerContextPublisher.cs`, `PipecatPlayerContextResolver.cs`, `PipecatContentLifecycle.cs`, ScreenFader/PeriscopeView |
| Unity catalog/bootstrap | GameEntry/GameCatalog and four game assets, `PipecatContextCatalog` reference asset, existing client config loader/bootstrap |

The main implementation choices refine the original plan:

- Context/tool schemas are selected per generation, avoiding a capability callback restoring or exposing stale tools during an ordinary reply.
- Runtime success evidence is retained on the active operation independently of the existing 32-entry runtime cache.
- Canonical JSON null tokens are used for context snapshots; shared fixtures caught a difference between in-memory string-null tokens and parsed JSON null that would otherwise break query reconciliation.
- The catalog reference is delivered through a separate Resources reference asset and copied into the runtime config, preserving the user's existing config-asset edits.
- No new provider, package, transport, model version or dependency upgrade was introduced.

## Verification performed

| Check | Result | What it establishes |
| --- | --- | --- |
| Python suite | **213 run: 201 passed, 12 optional checks skipped** | Existing regressions plus state validation, intent/clarification, tool gating, retries, supersession, cleanup, real worker barriers and prompt races |
| Ruff | **Passed** | Repository lint/import checks |
| Full Pyright comparison | **26 existing diagnostics before and after; zero new diagnostics** | No added type errors; existing optional VoxLock imports and older test annotations remain |
| C# device-free suite | **52 checks passed** | Production protocol encoders/coordinators/resolver, shared fixtures, no-op requests, lost-ACK query recovery, replay/cache turnover, deadlines, reconnect and all four scene mappings |
| C# runtime compilation | **Passed** | Full current runtime source tree against cached Unity 6000.6.7f1 references |
| C# editor compilation | **Passed** | Editor source, including the new production setter/config validator, against the compiled runtime assembly |
| Live WebRTC verifier | **Passed** | Seven applied context snapshots, four game IDs, stale-revision rejection and two language actions on one actual connection |
| Returned synthesis | **Passed at media level** | One English and one French fixed confirmation; non-silent decoded return audio, no RTVI errors in the final run |

The live run used Pipecat 1.12.0, cached multilingual Whisper/Kokoro assets, a silent input track and the deterministic local Ollama fixture. It sent typed “Speak English” / “Parle français” requests. The fixture deliberately returned text instead of a tool call, exercising the production deterministic rescue path.

Its simulated cabinet acknowledged a setting, used the actual backend runtime switch, supplied the original runtime request ID and replayed the completion notification. The result contained exactly:

```text
I now speak English.
Je parle maintenant français.
```

This is real WebRTC and real local synthesis with a simulated cabinet preference. It is not real LLM inference, human speech recognition, Unity PlayerPrefs execution or physical headset audibility. Temporary test servers were stopped after verification.

Detailed generated logs and JSON are local under ignored `bot/.speech-eval/`; model/audio caches and generated media were not committed. The committed verifier, fixtures and suites reproduce the checks without needing those generated artifacts.

### Checks that could not run

Unity batch startup exited with code **198**: “No valid Unity Editor license found.” The editor was installed, but not licensed. Compiler checks use Unity's cached reference lists and do not substitute for an asset import/build or scene run.

The following remain explicit acceptance work:

- Run the new production setter/PlayerPrefs/config-reference validator in a licensed editor.
- Run actual launcher → game → launcher transitions for all four games, including queued/failed loading, direct Editor Play and domain-reload-disabled reuse.
- Verify preference retention across a real Unity restart.
- Test the deployed real Ollama model and human bilingual language requests. Forced-language Whisper can misrecognize an opposite-language request.
- Verify right-grip capture, focus/mute behavior, returned speech and reconnect on the physical Quest/headset.

The implementation includes these checks/tools and the original acceptance matrix; their execution is not reported as passed.

## How to run and verify

Check out `feat/player-context-improvement` in both repositories. Use the project's existing environment and connection mode. From `PixelPilot/bot/`:

```bash
uv sync --locked
uv run bot.py
```

Use `uv run bot.py --profile compact` for the existing CPU development profile when its cached model is available. Connect Unity normally. Ask for English or French, observe the same existing settings UI, then enter/leave games and ask an unqualified controls question.

Configuration controls:

```yaml
player_context:
  enabled: true
  voice_language_requests: true
  language_request_timeout_secs: 360.0
```

The two capabilities can be disabled independently. Existing UI-driven language synchronization and ordinary conversation remain available.

Agent checks, from `bot/`:

```bash
uv run python -m unittest discover -s tests -v
uv run --no-sync ruff check .
uv run --no-sync pyright
uv run verify_player_context.py
```

The last command needs a running backend and simulates Unity's preference handling; it does not write the real cabinet's settings. The standard fixture on port 17861 can be used with a separate test config selecting model `fixture`; do not replace production Ollama with the fixture. See the verifier's module documentation and existing language-verification guides.

Unity checks, from the Unity repository:

```powershell
.\Tools\VoiceValidation\Run-PlayerContextChecks.ps1
.\Tools\VoiceValidation\Compile-PlayerContext.ps1
```

The first requires .NET 8+ tooling and the imported project's cached Newtonsoft assembly. The second requires installed Unity compiler files and an existing Library/Bee compile response file. Both keep generated outputs in a fresh temporary directory.

In a licensed editor, use **SeaWolf → Voice → Validate Player Context and Language Actions**, or batch-execute `PipecatPlayerContextValidation.Run`. It temporarily exercises the real setter and restores the original preference in a finally block. It checks persistence readback and config/catalog references; it does not perform a restart or load gameplay scenes.

## Commit history and integration

Code/test commits are intentionally separated:

| Step | PixelPilot |
| --- | --- |
| Contracts and session state | `12a5504` — define negotiated protocol and prompt state |
| Context composition | `22eb8a8` — current game/language without history mutation |
| Language behavior | `772196c` — persisted request and deferred confirmation |
| Hardening | `2904da3` — intent, capabilities, deadlines and schema races |
| Verification | `2f03105` — shared fixtures and live WebRTC verifier |

| Step | Unity |
| --- | --- |
| Protocol/coordinators | `927ade0` — capability negotiation and two-stage language operations |
| Lifecycle integration | `03da38c` — stable IDs, observed game state and canonical setter |
| Hardening | `cc84d50` — replay, null tokens, deadlines and session reset |
| Verification | `0867c8d` — shared fixtures and native/editor validation tools |
| Current-main compatibility | `d6d70eb` — align the shared grip-state definition |

A final documentation commit in each repository adds this report/status updates. The matching branch names and complete histories are available for review; main was not modified.

The current PixelPilot main commit was already an ancestor. Unity main has newer gameplay/audio/visual work; its current scene roots, catalog and lifecycle integration points were reviewed. The relevant grip-state change is aligned here. Unrelated gameplay/assets were not merged into this feature branch.

The five pre-existing Unity asset/package/project modifications remain uncommitted and outside the feature history. No user changes were reset or included in these commits.

For release, review the paired branches together, finish the licensed-editor/headset acceptance checks and start the updated backend before enabling the updated Unity client. Capability negotiation supports mixed-version rollout. Rollback can disable the extension capabilities or revert the feature commits while retaining the existing saved language/UI-driven path.
