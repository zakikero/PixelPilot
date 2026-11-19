# SeaWolf native Unity voice client on a LAN

The native SeaWolf client connects directly to PixelPilot's SmallWebRTC
transport. On a directly reachable LAN it needs no public hosting, browser,
WebRTC provider, or public STUN service.

## Start Pipecat, then choose the Unity connection mode

Use a SeaWolf build with the native SmallWebRTC voice client. After
[installing the beta dependencies and pulling the Ollama model](../README.md#start-a-browser-session),
start the backend from `bot/`:

```sh
uv run bot.py --profile compact
```

Use the same command for both modes. The backend listens on IPv4 interfaces
at port 7860 by default. Unity uses port `7860` and `/api/offer`. For a
supported NVIDIA host, omit `--profile compact` to use the standard CUDA
recognizer.

In Unity, choose **SeaWolf → Voice → Connection Mode**:

| Unity choice | Where Unity runs | Where Pipecat runs | Client endpoint |
| --- | --- | --- | --- |
| **Same Computer** (`SameComputer`) | Editor or desktop player, including PC VR / Quest Link | The same computer | `http://127.0.0.1:7860/api/offer` |
| **Quest to Laptop (LAN)** (`LocalNetwork`) | Standalone Quest, or an Editor/desktop LAN test client | A separate laptop on the same reachable LAN | `http://LAPTOP_LAN_ADDRESS:7860/api/offer` |

For **Same Computer**, choose the mode and press Play. No address entry is
needed. A stale saved endpoint cannot redirect this mode to a different host.
Running the Python server inside WSL and Unity on the same Windows computer
uses WSL's localhost forwarding; its actual WebRTC media path must still work.

For **Quest to Laptop (LAN)**, enter the laptop's complete private IPv4 address,
without a URL scheme, path, or port. The Unity Inspector's **Use this laptop's
LAN address** helper can fill the initial build default when the Editor runs
on the Pipecat laptop. With multiple active interfaces, select the intended
address explicitly. Enter the laptop's address, not the Quest's address.
The backend needs no different mode or startup flags.

### Change the destination in the running launcher

Open **Settings / Paramètres → Voice agent / Agent vocal**, choose
**Quest to laptop (LAN)**, enter the laptop's private IPv4 address, then choose
**Apply and connect**. Desktop users can type, paste, or use the mouse;
a controller-accessible keypad is available for VR. Desktop and Quest Link
users can also choose **Same Computer**. Standalone Android uses LAN mode.

Applying a valid address saves the mode and host in that installation's
`pipecat-client.json`, retains microphone/volume/timeouts, and reconnects the
voice client immediately. A rejected address or failed save leaves the current
connection intact. The runtime choice belongs to that installation and does
not modify the Unity Resources asset or another device's preferences.

An older APK needs one new **Development Build** to acquire these launcher
controls and the updated Android network policy. After that, changing private
IPv4 addresses in the launcher does not require rebuilding the APK. Address
selection does not configure the destination laptop's firewall or WSL: that
laptop must already expose Pipecat, and headset-scoped firewall rules must use
the current laptop and Quest IPs.

Use the laptop's current address from its network settings. A standalone
Quest uses LAN mode because `127.0.0.1` refers to the headset itself.

The selected mode is explicit; the client does not silently force desktop
clients back to localhost when **Local Network** is selected. Existing JSON
without a mode keeps the packaged/Inspector choice. Mode-selection controls
update the saved Unity choice as well as the local runtime mode fields while
preserving audio preferences. A native headset has its own packaged/runtime
configuration and does not read the Editor computer's local JSON file.

The shared `config.yaml` leaves `runtime.webrtc_idle_timeout_secs` disabled
so a muted session stays available. It enables conversation logs and cabinet
tools and disables the wake phrase. Unity uses its own capture and playback
devices. Pass `--config` to use a different backend configuration.

Only one active/starting session is admitted per process. Disconnect the browser
test client before connecting SeaWolf. A competing client receives a
`pixelpilot` / `busy` app message and is disconnected; it should back off rather
than displacing the existing session.

## Endpoint and network contract

Both modes use the same Pipecat transport, port `7860`, offer path `/api/offer`,
and RTVI protocol. Only the selected destination host changes. There is no
public hosting, external signaling service, or public STUN server in this
setup. `/status` checks HTTP availability; Unity keeps the light yellow until
real ICE/data-channel/audio/agent readiness.

For a persisted mode override, the named values are `SameComputer` and
`LocalNetwork`. A minimal LAN example is:

```json
{
  "connectionMode": "LocalNetwork",
  "lanServerAddress": "192.168.1.50"
}
```

The address is an example, not the laptop's verified address. Prefer the Unity
mode controls for routine changes. Old `serverBaseUrl`, `offerPath`, or disabled
`autoConnect` values cannot redirect the selected mode; the effective endpoint
is derived from the mode and LAN-host field. Optional audio preferences retain
their existing behavior.

Selecting **Local Network** establishes which host Unity should contact; it
does not create a missing network route. The laptop and Quest must have
reachable TCP signaling and UDP media paths. A physical Quest connection must
be validated separately from the same-computer Editor connection.

The Unity integration permits HTTP only in the Editor and **Development
Builds** (`DevelopmentOnly`); these paired HTTP modes are rejected for release
builds. The generated Android development policy permits cleartext at its base
level because Android domain rules cannot express a private-IP subnet, and the
user may change the destination after installation. The Unity client restricts
LAN destinations to complete private IPv4 addresses and disables signaling
redirects. Certificate validation is not disabled. A release deployment needs
a separate trusted HTTPS design.

Allow signaling TCP 7860 and the actual negotiated UDP media paths on the
intended LAN interfaces. Avoid guest Wi-Fi/client isolation. Do not expose the
development runner publicly or configure router port forwarding for this task.
No ICE servers are configured by default; `--ice-servers` or
`PIPECAT_ICE_SERVERS` can supply deliberately chosen STUN/TURN infrastructure if
a particular network needs it. Both peers need suitable ICE configuration.

### WSL

Windows localhost HTTP forwarding and TCP port proxies do not carry WebRTC's UDP
media. WSL-private ICE candidates may be unreachable from a physical Quest or
second laptop. Use a verified mirrored/routed WSL setup and suitable Windows,
Hyper-V, and Linux firewall rules, or deploy on a directly reachable LAN host.
Inspect a real negotiated candidate pair instead of substituting Windows IP
strings into SDP. HTTP working on Windows alone is insufficient. System network
settings are a deployment choice, not changed automatically by the game.

The companion Unity repository contains the reproducible
[WSL/Quest LAN setup guide](https://gitlab.com/polytechnique-montr-al/log89xx/26-3/equipe-9/sea-wolf-classic/-/blob/main/Docs/WSL-Quest-LAN-Setup.md)
and a `Tools/VoiceSetup` firewall helper parameterized with the laptop and
Quest IPs. The guide shows `%USERPROFILE%\.wslconfig`, the mirrored/host-loopback
settings, the required WSL restart, scoped Private-network rules, validation,
and rollback. The settings are applied on each Windows laptop; cloning a
repository does not apply administrator-level networking changes.

## Native protocol contract

The agent accepts an optional `request_data.language` value of `en` or `fr` in
the initial `POST /api/offer` body. It selects recognition, response language,
Kokoro voice, and spoken tool confirmations before model startup. Omitting it
uses the server default (French unless overridden). An invalid supplied value
ends the session before model allocation. During the connection, an RTVI
`set-language` client message can update the whole agent after the current turn
finishes, without reconnecting. `get-language` reports active and pending state.

See the [runtime language protocol](UNITY_RUNTIME_LANGUAGE.md) for the
correlated responses and the [player context protocol](PLAYER_CONTEXT_IMPROVEMENT/README.md)
for negotiated spoken language actions and launcher/game snapshots.

The inspected pinned environment is Pipecat `1.12.0`, RTVI protocol `2.1.0`.
Recheck installed sources after changing dependencies.

- `POST /api/offer` directly creates a new conversation. Send complete offer
  SDP, `type: "offer"`, `pc_id: null`, and `restart_pc: false`. The answer has
  `sdp`, `type: "answer"`, and `pc_id`. Do not additionally call `/start` for the
  same direct session.
- Optional trickle ICE uses `PATCH /api/offer` with `pc_id` and `candidates`.
  Candidate fields are `candidate`, `sdp_mid`, and `sdp_mline_index`. Queue them
  until a valid answer ID exists. Complete non-trickle ICE is simpler on a LAN.
- Audio must be the first transceiver, index zero. Audio-only offers work;
  this backend requires no dummy video track or video capture.
- Create an ordered `chat` data channel before offering. Send text beginning
  `ping: ` about once per second while open. The server does not reply with
  pong; missed pings contribute to disconnect detection.
- Send mute notification using
  `{"type":"signalling","message":{"type":"trackStatus","receiver_index":0,"enabled":false}}`.
  The installed audio receiver does not discard samples from this flag. The
  client must suppress its outgoing microphone track/PCM itself.
- After channel opening send the RTVI envelope below and wait for `bot-ready`.
  PipelineWorker installs RTVI automatically. Early app messages queue while
  the transport/pipeline starts. The `about.library` field is required.

```json
{
  "label": "rtvi-ai",
  "type": "client-ready",
  "id": "a-unique-message-id",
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

Transport `signalling` and RTVI are separate message families. Handle
`signalling` / `peerLeft` and `renegotiate` without leaving a broken session green.
HTTP success and completed SDP are insufficient: ready requires WebRTC/ICE
connected, an open channel, bot-ready, and an authorized usable local audio path.

## Unity actions and address changes

The shared configuration enables tools for launching the four catalog games,
returning to the menu, and changing the cabinet or music volume. Commands use an RTVI
`server-message` containing `data.t: "seawolf-command"`, an ID and action.
Unity returns a correlated `client-message` with
`data: {"t": "seawolf-command-result", "d": {"id": "...", "ok": true, "message": "..."}}`.
A tool confirms success after Unity reports it. A missing response times out.

Changing the destination closes the previous voice session and starts a new
conversation. A disconnect during model loading or Ollama warm-up now stops
startup and cleans its resources. Native model constructors cannot be forcibly
interrupted: cleanup finishes before the single-session admission slot is
released. A disconnect during runner handoff is retained when the runner starts.

Hold the **right-controller grip** to talk and release it to stop transmitting.
After a language change blocks input, release and press the grip again before
starting a new utterance.

## Troubleshooting and validation

| Symptom | Check |
| --- | --- |
| HTTP unavailable | Selected Unity mode, laptop host in LAN mode, server process, TCP7860, firewall, Wi-Fi isolation |
| Offer succeeds but ICE fails | UDP routing/firewall, WSL-private candidates, selected ICE pair; changing mode or HTTP proxying is insufficient |
| No bot-ready | Client-ready envelope/version, model startup or Ollama logs, readiness deadline |
| busy | Disconnect the other browser/Unity client; the backend admits one session |
| Muted icon but speech still arrives | Gate real outgoing samples; trackStatus alone is not audio muting |
| No speech/reply | OS mic permission/device, actual sender/receiver audio, output device, VAD and inference logs |
| Speaker feedback | Validate with a headset; Unity capture may lack browser echo cancellation |
| Five-minute silent-session expiry | Confirm `runtime.webrtc_idle_timeout_secs` is `null` in `config.yaml` |

Validate a real spoken round trip on Quest and a second laptop. Remain muted for
more than five minutes, then speak again; check the same intended conversation
survives. Test disconnect/reconnect, focus loss, and grip release; capture must
remain off while the app is unfocused or the grip is released. If speech was
interrupted by a disconnect, release and press the grip after reconnecting.
Verify microphone input and reply audio on the actual headset.
