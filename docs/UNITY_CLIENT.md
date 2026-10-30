# SeaWolf native Unity voice client on a LAN

The native SeaWolf client connects directly to PixelPilot's SmallWebRTC
transport. On a directly reachable LAN it needs no public hosting, browser,
WebRTC provider, or public STUN service.

## Paired branch quick start

Check out `feature/seawolf-pipecat-webrtc` in both repositories. With the existing
agent dependencies and local model service available, start Pipecat from `bot`:

```bash
uv run bot.py
```

Then open SeaWolf and press **Play**. No host/port/config flags or Unity address
editing are required for the same-computer Editor test.

This branch explicitly binds SmallWebRTC to `0.0.0.0:7860` and automatically
selects `config.seawolf.yaml`. The companion Unity Editor connects to
`http://127.0.0.1:7860/api/offer`. The binding accepts the loopback connection;
`0.0.0.0` is not a client destination. Starting the Python server inside WSL and
playing Unity on the same Windows computer uses WSL's localhost forwarding,
with the actual WebRTC peer-to-peer media path checked separately.

The dedicated config preserves the conversation through long muted gameplay.
It is a self-contained snapshot of the ordinary settings with only
`runtime.webrtc_idle_timeout_secs` changed to `null`; startup, heartbeat,
generation, and inference-queue safeguards remain active. No wake phrase is
required. Host audio device indexes are ignored by the WebRTC client.

Explicit CLI flags remain available for diagnostics, but the paired flow above
needs none. `-t local` retains ordinary `config.yaml`, and an explicit
`--config` still selects the requested file. A stale `PIXELPILOT_CONFIG` shell
or `.env` value does not override the paired branch's no-argument startup.

Only one active/starting session is admitted per process. Disconnect the browser
test client before connecting SeaWolf. A competing client receives a
`pixelpilot` / `busy` app message and is disconnected; it should back off rather
than displacing the existing session.

## Endpoint and network contract

The ready-to-test Editor pair is fixed to port `7860`, offer path `/api/offer`,
and same-host loopback. There is no public hosting, external signaling service,
or public STUN server in this setup. `/status` checks HTTP availability; Unity
keeps the light yellow until real ICE/data-channel/audio/agent readiness.

A physical Quest is a different network host: its `127.0.0.1` refers to the
headset. The same-computer Editor pairing does not by itself establish physical
Quest access to WSL-private UDP candidates. The WSL notes below describe that
remaining deployment boundary; it must not be claimed as tested merely because
the Windows Editor pair works.

The Unity integration permits insecure HTTP downloads only in the Editor and
**development builds** (`DevelopmentOnly`). An ordinary release player requires
an HTTPS server URL with a certificate trusted by that device; do not bypass
certificate validation. Android development builds additionally use host-scoped
network-security rules: confirm that the configured LAN host is covered, and
update/rebuild the development application when its allowed host list changes.
There is no blanket always-allowed cleartext policy for release builds.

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
settings are a deployment choice, not changed automatically by this integration.

## Native protocol contract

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

## Troubleshooting and validation

| Symptom | Check |
| --- | --- |
| HTTP unavailable | Server process, bind address, actual LAN IP, TCP port, firewall, Wi-Fi isolation |
| Offer succeeds but ICE fails | UDP routing/firewall, WSL-private candidates, selected ICE pair; HTTP proxying is insufficient |
| No bot-ready | Client-ready envelope/version, model startup or Ollama logs, readiness deadline |
| busy | Disconnect the other browser/Unity client; the backend admits one session |
| Muted icon but speech still arrives | Gate real outgoing samples; trackStatus alone is not audio muting |
| No speech/reply | OS mic permission/device, actual sender/receiver audio, output device, VAD and inference logs |
| Speaker feedback | Validate with a headset; Unity capture may lack browser echo cancellation |
| Five-minute silent-session expiry | Confirm startup selected config.seawolf.yaml rather than ordinary config.yaml |

Validate a real spoken round trip on Quest and a second laptop. Remain muted for
more than five minutes, then speak again; check the same intended conversation
survives. Test disconnect/reconnect and confirm capture remains off after focus
loss or recovery. An HTTP check or mocked signaling test does not establish
end-to-end audio interoperability.
## Paired startup verified on 2026-10-30

A plain `uv run bot.py` launch selected the paired defaults and returned HTTP
200 from Windows at `http://127.0.0.1:7860/status`. The native Unity client then
connected to this real Pipecat process with stale client JSON deliberately set
to another address and disabled: the paired branch's endpoint won, and SDP/ICE,
remote audio negotiation, RTVI `bot-ready`, and keepalive passed against the
actual initialized pipeline. No model downloads were needed. This established
real agent connection readiness, not a physical-microphone or spoken-response
test. The controlled test process was stopped afterward; the pre-existing
Ollama service was preserved. The backend regression suite passed 67 tests.