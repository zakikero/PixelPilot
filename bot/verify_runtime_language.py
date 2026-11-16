"""Switch languages during replies on ONE WebRTC connection, without Unity.

Start bot.py separately, then run:
    uv run verify_runtime_language.py --languages en fr en
Each change is requested while the previous answer is being spoken. Recordings
and correlated acknowledgements are saved under .speech-eval/.
"""

import argparse
import asyncio
import contextlib
import json
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import numpy as np
from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription
from av import AudioResampler

from pixelpilot.localization import configure_session
from pixelpilot.settings import load_config
from verify_runtime import QUESTIONS, save_wav, synthesize_question
from verify_webrtc_language import ReplayTrack


async def verify(args):
    languages = args.languages
    clips = {}
    for code in dict.fromkeys(languages):
        clips[code] = await synthesize_question(
            configure_session(load_config(), {"language": code})
        )
    ready = asyncio.Event()
    pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))
    track = ReplayTrack(clips[languages[0]], ready)
    pc.addTrack(track)
    channel = pc.createDataChannel("chat", ordered=True)
    responses: dict[str, asyncio.Future] = {}
    changes: dict[int, dict[str, Any]] = {}
    errors = []
    tasks = []
    segments = set()
    turns: list[dict[str, Any]] = [
        {
            "language": code,
            "audio": bytearray(),
            "user": [],
            "agent": [],
            "done": asyncio.Event(),
            "stopped_at": None,
        }
        for code in languages
    ]
    current = 0

    def send(kind, data, request_id=None):
        request_id = request_id or uuid4().hex
        channel.send(json.dumps({"label": "rtvi-ai", "type": kind, "id": request_id, "data": data}))
        return request_id

    def command(kind, data):
        request_id = uuid4().hex
        future = asyncio.get_running_loop().create_future()
        responses[request_id] = future
        send("client-message", {"t": kind, "d": data}, request_id)
        return request_id, future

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
                    "library": "pixelpilot-runtime-language-test",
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
        turn = turns[current]
        if kind == "bot-ready":
            ready.set()
        elif kind == "user-transcription" and data.get("final"):
            turn["user"].append(data.get("text", ""))
        elif kind == "bot-output" and data.get("spoken"):
            segment = data.get("segment_id")
            if segment not in segments:
                segments.add(segment)
                turn["agent"].append(data.get("text", ""))
        elif kind == "bot-started-speaking" and current < len(languages) - 1:
            if current not in changes:
                request_id, future = command("set-language", {"language": languages[current + 1]})
                changes[current] = {
                    "request_id": request_id,
                    "future": future,
                    "requested_at": time.monotonic(),
                }
        elif kind == "bot-stopped-speaking":
            turn["stopped_at"] = time.monotonic()
            turn["done"].set()
        elif kind == "server-response":
            future = responses.get(message.get("id"))
            if future is not None and not future.done():
                future.set_result({"data": data.get("d"), "received_at": time.monotonic()})
        elif kind == "error":
            errors.append(data)
        elif kind == "server-message" and data.get("t") == "seawolf-command":
            send(
                "client-message",
                {
                    "t": "seawolf-command-result",
                    "d": {"id": data["id"], "ok": True, "message": "fait"},
                },
            )

    @pc.on("track")
    def remote_track(remote):
        if remote.kind != "audio":
            return

        async def capture():
            resampler = AudioResampler(format="s16", layout="mono", rate=24000)
            while True:
                frame = await remote.recv()
                for converted in resampler.resample(frame):
                    chunk = converted.to_ndarray().tobytes()
                    audio = turns[current]["audio"]
                    if audio or np.max(np.abs(np.frombuffer(chunk, dtype=np.int16))) > 16:
                        audio.extend(chunk)

        tasks.append(asyncio.create_task(capture()))

    reports = []
    try:
        await pc.setLocalDescription(await pc.createOffer())
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.post(
                args.endpoint,
                json={
                    "sdp": pc.localDescription.sdp,
                    "type": pc.localDescription.type,
                    "pc_id": None,
                    "restart_pc": False,
                    "request_data": {"language": languages[0]},
                },
            )
            response.raise_for_status()
        answer = response.json()
        await pc.setRemoteDescription(RTCSessionDescription(sdp=answer["sdp"], type=answer["type"]))
        await asyncio.wait_for(ready.wait(), args.timeout)
        _, future = command("get-language", {})
        initial = (await asyncio.wait_for(future, args.timeout))["data"]
        if not initial["ok"] or initial["language"] != languages[0]:
            raise RuntimeError(f"Unexpected initial language: {initial}")
        for index, code in enumerate(languages):
            if index:
                current = index
                track.play(clips[code])
            turn = turns[index]
            await asyncio.wait_for(turn["done"].wait(), args.timeout)
            await asyncio.sleep(0.4)
            if not turn["audio"] or not turn["user"] or not turn["agent"]:
                raise RuntimeError(f"Turn {index + 1} did not return speech and transcripts")
            path = args.output_dir / f"runtime-switch-{index + 1}-{code}.wav"
            save_wav(path, turn["audio"])
            report = {
                "language": code,
                "input_text": QUESTIONS[code],
                "recognized_text": " ".join(turn["user"]),
                "reply": " ".join(turn["agent"]),
                "output_wav": str(path.resolve()),
                "output_audio_bytes": len(turn["audio"]),
            }
            if index < len(languages) - 1:
                change = changes.get(index)
                if change is None:
                    raise RuntimeError("Did not receive bot-started-speaking to trigger the change")
                response = await asyncio.wait_for(change["future"], args.timeout)
                result = response["data"]
                if not result["ok"] or result.get("status") != "applied":
                    raise RuntimeError(f"Language change failed: {result}")
                if result["language"] != languages[index + 1]:
                    raise RuntimeError(f"Acknowledged the wrong language: {result}")
                if result["changed"] and response["received_at"] < turn["stopped_at"]:
                    raise RuntimeError("Language change was acknowledged before speech stopped")
                report["next_language_ack"] = result
                report["change_requested_during_speech"] = (
                    change["requested_at"] < turn["stopped_at"]
                )
                _, future = command("get-language", {})
                state = (await asyncio.wait_for(future, args.timeout))["data"]
                if state["language"] != result["language"] or state["pending_language"] is not None:
                    raise RuntimeError(f"State query disagrees with acknowledgement: {state}")
            reports.append(report)
        if errors:
            raise RuntimeError(f"Pipeline reported errors: {errors}")
        result = {
            "languages": languages,
            "same_connection": True,
            "pc_id": answer["pc_id"],
            "turns": reports,
            "pipeline_errors": errors,
            "scope": "Real WebRTC/STT/TTS; LLM quality depends on the configured backend",
        }
        args.output_dir.mkdir(parents=True, exist_ok=True)
        (args.output_dir / "runtime-language-switches.json").write_text(
            json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        return result
    finally:
        for task in tasks:
            task.cancel()
        for task in tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        await pc.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--languages", nargs="+", choices=["en", "fr"], default=["en", "fr", "en"])
    parser.add_argument("--endpoint", default="http://127.0.0.1:7860/api/offer")
    parser.add_argument("--timeout", type=float, default=135)
    parser.add_argument("--output-dir", type=Path, default=Path(".speech-eval"))
    args = parser.parse_args()
    if len(args.languages) < 2:
        parser.error("Supply at least two languages to verify a runtime change")
    print(json.dumps(asyncio.run(verify(args)), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
