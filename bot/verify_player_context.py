"""Exercise context and language-action completion over real WebRTC, with a simulated cabinet.

Start the backend separately. This sends typed language requests and silent audio;
it does not test recognition of a human request, Unity persistence or headset audio.
"""

import argparse
import asyncio
import json
import time
from pathlib import Path
from uuid import uuid4

import httpx
import numpy as np
from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription

from verify_webrtc_language import ReplayTrack


async def verify(args):
    ready = asyncio.Event()
    stopped = asyncio.Event()
    pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))
    pc.addTrack(ReplayTrack(b"", ready))
    channel = pc.createDataChannel("chat", ordered=True)
    futures = {}
    tasks = []
    operations = asyncio.Queue()
    output = []
    errors = []
    setting_revision = 0
    epoch = None
    audio_bytes = 0
    audio_peak = 0.0

    def send(kind, data, request_id=None):
        channel.send(
            json.dumps(
                {"label": "rtvi-ai", "type": kind, "id": request_id or uuid4().hex, "data": data}
            )
        )

    async def command(kind, data, request_id=None):
        request_id = request_id or uuid4().hex
        future = asyncio.get_running_loop().create_future()
        futures[request_id] = future
        try:
            send("client-message", {"t": kind, "d": data}, request_id)
            return await asyncio.wait_for(future, args.timeout)
        finally:
            futures.pop(request_id, None)

    async def preference(data):
        nonlocal setting_revision
        try:
            assert data["context_epoch"] == epoch
            setting_revision += 1
            send(
                "client-message",
                {
                    "t": "seawolf-command-result",
                    "d": {
                        "id": data["id"],
                        "ok": True,
                        "status": "setting-accepted",
                        "language": data["language"],
                        "settings_revision": setting_revision,
                        "message": "",
                    },
                },
            )
            runtime_id = uuid4().hex
            applied = await command("set-language", {"language": data["language"]}, runtime_id)
            assert applied["ok"] and applied["status"] == "applied", applied
            completion = {
                "command_id": data["id"],
                "context_epoch": epoch,
                "settings_revision": setting_revision,
                "language": data["language"],
                "status": "applied",
                "runtime_request_id": runtime_id,
            }
            completion_id = uuid4().hex
            result = await command("voice-language-result", completion, completion_id)
            assert result["ok"] and result["status"] == "confirmation-queued", result
            # A replay must acknowledge the same decision without another success utterance.
            assert await command("voice-language-result", completion, completion_id) == result
            await operations.put({"language": data["language"], "decision": result})
        except Exception as error:
            await operations.put(error)

    async def ping():
        while channel.readyState == "open":
            channel.send(f"ping: {time.time()}")
            await asyncio.sleep(1)

    @channel.on("open")
    def opened():
        tasks.append(asyncio.create_task(ping()))
        send(
            "client-ready",
            {
                "version": "2.1.0",
                "about": {
                    "library": "pixelpilot-context-verifier",
                    "library_version": "1.0.0",
                    "platform": "python",
                },
            },
        )

    @channel.on("message")
    def received(raw):
        if not isinstance(raw, str) or not raw.startswith("{"):
            return
        message = json.loads(raw)
        kind, data = message.get("type"), message.get("data") or {}
        if kind == "bot-ready":
            ready.set()
        elif kind == "server-response":
            future = futures.get(message.get("id"))
            if future is not None and not future.done():
                future.set_result(data.get("d"))
        elif kind == "server-message" and data.get("t") == "seawolf-command":
            if data.get("action") == "set_language":
                tasks.append(asyncio.create_task(preference(data)))
            else:
                errors.append({"unexpected_action": data.get("action")})
        elif kind == "bot-output" and data.get("spoken"):
            output.append(data.get("text", ""))
        elif kind == "bot-stopped-speaking":
            stopped.set()
        elif kind == "error":
            errors.append(data)

    @pc.on("track")
    def audio(track):
        async def drain():
            nonlocal audio_bytes, audio_peak
            while True:
                frame = await track.recv()
                audio_bytes += frame.samples * 2
                audio_peak = max(
                    audio_peak, float(np.max(np.abs(frame.to_ndarray().astype(np.float32))))
                )

        tasks.append(asyncio.create_task(drain()))

    snapshots = []
    language_operations = []
    try:
        await pc.setLocalDescription(await pc.createOffer())
        assert pc.localDescription is not None
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.post(
                args.endpoint,
                json={
                    "sdp": pc.localDescription.sdp,
                    "type": "offer",
                    "pc_id": None,
                    "restart_pc": False,
                    "request_data": {"language": "fr"},
                },
            )
            response.raise_for_status()
        answer = response.json()
        await pc.setRemoteDescription(RTCSessionDescription(sdp=answer["sdp"], type=answer["type"]))
        await asyncio.wait_for(ready.wait(), args.timeout)
        capabilities = await command(
            "player-context-capabilities",
            {"version": 1, "supported": ["player-context-v1", "voice-language-request-v1"]},
        )
        assert capabilities["ok"] and len(capabilities["enabled"]) == 2, capabilities
        epoch = capabilities["context_epoch"]
        states = (
            [("launcher", None, "game_selection"), ("transitioning", None, None)]
            + [
                ("in_game", "sea_wolf_" + game, None)
                for game in ("classic", "reborn", "escape", "hunt")
            ]
            + [("launcher", None, "hub")]
        )
        for revision, (location, game, view) in enumerate(states, 1):
            packet = {
                "version": 1,
                "context_epoch": epoch,
                "revision": revision,
                "location": location,
                "game_id": game,
                "launcher_view": view,
            }
            assert (await command("set-player-context", packet))["ok"]
            state = await command("get-player-context", {})
            assert state["revision"] == revision and state["game_id"] == game, state
            snapshots.append(state)
        stale = await command(
            "set-player-context",
            {"version": 1, "context_epoch": epoch, "revision": 1, "location": "unknown"},
        )
        assert stale["code"] == "stale-context", stale
        for language, text in (("en", "Speak English"), ("fr", "Parle français")):
            stopped.clear()
            send("send-text", {"content": text})
            operation = await asyncio.wait_for(operations.get(), args.timeout)
            if isinstance(operation, Exception):
                raise operation
            assert operation["language"] == language
            await asyncio.wait_for(stopped.wait(), args.timeout)
            state = await command("get-language", {})
            assert state["language"] == language and state["pending_language"] is None
            language_operations.append(operation)
        assert not errors, errors
        assert audio_bytes > 0 and audio_peak > 0, "The received audio track stayed silent"
        assert sum("I now speak English" in text for text in output) == 1, output
        assert sum("Je parle maintenant français" in text for text in output) == 1, output
        report = {
            "scope": "real WebRTC; typed requests; simulated Unity setting; no headset or human STT",
            "snapshots": snapshots,
            "operations": language_operations,
            "spoken_output": output,
            "received_audio_bytes": audio_bytes,
            "received_audio_peak": audio_peak,
            "errors": errors,
        }
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        print(
            f"PASS: {len(snapshots)} context snapshots and two language actions. Report: {args.output}"
        )
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await pc.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--endpoint", default="http://127.0.0.1:7860/api/offer")
    parser.add_argument("--timeout", type=float, default=180)
    parser.add_argument("--output", type=Path, default=Path(".speech-eval/player-context.json"))
    asyncio.run(verify(parser.parse_args()))
