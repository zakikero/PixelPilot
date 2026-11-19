# Unity player context and spoken language requests

The SeaWolf client publishes its observed launcher or game location to the
agent and can apply spoken English or French requests to its saved cabinet
setting. Both extensions use the same ordered WebRTC `chat` data channel as
the [runtime language protocol](../UNITY_RUNTIME_LANGUAGE.md).

## Capability negotiation

After `bot-ready`, send an RTVI `client-message` with
`data.t: "player-context-capabilities"` and this body in `data.d`:

```json
{
  "version": 1,
  "supported": ["player-context-v1", "voice-language-request-v1"]
}
```

The correlated `server-response` returns the negotiated `enabled` list,
the connection's `context_epoch`, `game_registry_version`, and
`language_request_timeout_secs`. Use only enabled extensions and repeat
negotiation on reconnect. The settings in `player_context` control which
extensions are available. The spoken request path also needs
`arcade.tools_enabled` and the Unity bridge.

## Publish observed location

Send the complete snapshot with `data.t: "set-player-context"` once the
location changes. For example:

```json
{
  "version": 1,
  "context_epoch": "epoch-from-negotiation",
  "revision": 4,
  "location": "in_game",
  "game_id": "sea_wolf_hunt"
}
```

| Location | Required fields and meaning |
| --- | --- |
| `unknown` | No confirmed location |
| `launcher` | `launcher_view` is `hub`, `game_selection`, or `other` |
| `transitioning` | Transition in progress. Optional `target_game_id` and `previous_game_id` |
| `in_game` | `game_id` identifies the confirmed loaded game root |

The optional `cause_command_id` correlates a snapshot with an action. The
stable game IDs are `sea_wolf_classic`, `sea_wolf_reborn`,
`sea_wolf_escape`, and `sea_wolf_hunt`. A loaded game root identifies
the current game. Live round data such as score and enemies is unavailable.

Use increasing revisions within an epoch. The server accepts gaps,
rejects stale epochs or revisions, and rejects conflicting content for
the same revision. Repeating a request ID with the same body can replay its
acknowledgement. Send `get-player-context` with an empty object to read the
current snapshot and revision. See the [shared protocol test cases](protocol-fixtures.json).

The agent uses the latest snapshot when preparing an Ollama request.
A gameplay question without a named game uses the confirmed context.
A question that names another game uses that game's guide. Context packets
update session state without adding dialogue or triggering a reply.

## Complete a spoken language request

1. PixelPilot sends a `seawolf-command` with `action: "set_language"`,
   the command `id`, `language`, `context_epoch`, and `sequence`.
2. Unity uses its canonical language setter and returns
   `seawolf-command-result` with the matching `id`, `ok: true`,
   `status: "setting-accepted"`, `language`, and `settings_revision`.
3. Unity applies the profile through the existing `set-language` route
   and waits for the matching applied result. A same-language request also
   obtains a verified runtime acknowledgement.
4. Unity sends a `voice-language-result` client message. Its body includes
   `command_id`, `context_epoch`, `settings_revision`, `language`,
   `status`, and the `runtime_request_id` for an applied result.
   Supported statuses are `applied`, `failed`, and `superseded`.
5. PixelPilot verifies the runtime result and latest intent, waits for the
   originating turn, and queues one confirmation in the applied language.
   The correlated response reports `confirmation-queued` on success.

Unity can acknowledge preference acceptance before voice synchronization
finishes. Keep command IDs, epochs, and revisions when reconciling uncertain
results. A newer setting supersedes an outstanding voice request, and
replayed completion messages reuse the decision without repeating the
confirmation. The default operation deadline is 360 seconds. Reconnect
starts a new operation history from the saved language setting.

## Verify

Start the WebRTC backend and run this from `bot/`:

```sh
uv run verify_player_context.py
```

The script checks capability negotiation, launcher and game snapshots,
stale revisions, language completion, and duplicate acknowledgements. It
saves `.speech-eval/player-context.json` from a real WebRTC connection
with typed language requests and simulated Unity setting changes. Test
live speech, persisted cabinet settings, and actual scene transitions on
the headset using the [Unity checklist](../UNITY_CLIENT.md#troubleshooting-and-validation).
