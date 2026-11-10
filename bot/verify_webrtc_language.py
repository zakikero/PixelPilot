"""Replay speech through /api/offer without Unity; save returned audio and RTVI text.

Start bot.py separately. Example: uv run verify_webrtc_language.py --language en
This uses real WebRTC media. Synthetic input does not establish human/room audio quality.
"""

import argparse
import asyncio
import contextlib
import json
import time
import wave
from fractions import Fraction
from pathlib import Path
from uuid import uuid4

import httpx
import numpy as np
from aiortc import AudioStreamTrack, RTCConfiguration, RTCPeerConnection, RTCSessionDescription
from av import AudioFrame, AudioResampler

from pixelpilot.localization import configure_session
from pixelpilot.settings import load_config
from verify_runtime import QUESTIONS, save_wav, synthesize_question


class ReplayTrack(AudioStreamTrack):
    def __init__(self, pcm, ready):
        super().__init__()
        self.pcm = pcm
        self.ready = ready
        self.offset = 0
        self.pts = 0
        self.started = None

    def play(self, pcm):
        """Supply the next utterance without replacing the WebRTC track."""
        self.pcm = pcm
        self.offset = 0

    async def recv(self):
        if self.started is None:
            self.started = time.monotonic()
        await asyncio.sleep(max(0, self.started + self.pts / 16000 - time.monotonic()))
        chunk = bytes(640)
        if self.ready.is_set() and self.offset < len(self.pcm):
            chunk = self.pcm[self.offset : self.offset + 640].ljust(640, b"\0")
            self.offset += 640
        frame = AudioFrame.from_ndarray(
            np.frombuffer(chunk, dtype=np.int16).reshape(1, -1), format="s16", layout="mono"
        )
        frame.sample_rate = 16000
        frame.time_base = Fraction(1, 16000)
        frame.pts = self.pts
        self.pts += 320
        return frame


async def verify(args):
    body = {"language": args.language}
    config = configure_session(load_config(), body)
    if args.input_wav:
        with wave.open(str(args.input_wav), "rb") as recording:
            if (recording.getnchannels(), recording.getsampwidth(), recording.getframerate()) != (
                1,
                2,
                16000,
            ):
                raise ValueError("--input-wav requires mono 16-bit PCM at 16000 Hz")
            pcm = recording.readframes(recording.getnframes())
    else:
        pcm = await synthesize_question(config, args.text)

    ready, done = asyncio.Event(), asyncio.Event()
    pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))
    pc.addTrack(ReplayTrack(pcm, ready))  # Audio must be transceiver zero.
    channel = pc.createDataChannel("chat", ordered=True)
    tasks = []
    audio = bytearray()
    transcripts = {"user": [], "agent": []}
    events = []
    seen_segments = set()
    errors = []

    def send(kind, data):
        channel.send(
            json.dumps({"label": "rtvi-ai", "type": kind, "id": uuid4().hex, "data": data})
        )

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
                    "library": "pixelpilot-language-test",
                    "library_version": "1.0.0",
                    "platform": "python",
                },
            },
        )

    @channel.on("message")
    def message_received(raw):
        if not isinstance(raw, str) or not raw.startswith("{"):
            return
        message = json.loads(raw)
        kind = message.get("type")
        data = message.get("data") or {}
        events.append(kind)
        if kind == "bot-ready":
            ready.set()
        elif kind == "user-transcription" and data.get("final"):
            transcripts["user"].append(data.get("text", ""))
        elif kind == "bot-output" and data.get("spoken"):
            segment_id = data.get("segment_id")
            if segment_id not in seen_segments:
                seen_segments.add(segment_id)
                transcripts["agent"].append(data.get("text", ""))
        elif kind == "error":
            errors.append(data)
        elif kind == "bot-stopped-speaking":
            done.set()
        elif kind == "server-message" and data.get("t") == "seawolf-command":
            # A minimal deterministic cabinet result; no real game action occurs.
            send(
                "client-message",
                {
                    "t": "seawolf-command-result",
                    "d": {"id": data["id"], "ok": True, "message": "fait"},
                },
            )

    @pc.on("track")
    def track_received(track):
        if track.kind != "audio":
            return

        async def capture():
            resampler = AudioResampler(format="s16", layout="mono", rate=24000)
            while True:
                frame = await track.recv()
                for converted in resampler.resample(frame):
                    chunk = converted.to_ndarray().tobytes()
                    if audio or np.max(np.abs(np.frombuffer(chunk, dtype=np.int16))) > 16:
                        audio.extend(chunk)

        tasks.append(asyncio.create_task(capture()))

    try:
        offer = await pc.createOffer()
        await pc.setLocalDescription(offer)
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.post(
                args.endpoint,
                json={
                    "sdp": pc.localDescription.sdp,
                    "type": pc.localDescription.type,
                    "pc_id": None,
                    "restart_pc": False,
                    "request_data": body,
                },
            )
            response.raise_for_status()
        answer = response.json()
        await pc.setRemoteDescription(RTCSessionDescription(sdp=answer["sdp"], type=answer["type"]))
        await asyncio.wait_for(ready.wait(), timeout=args.timeout)
        await asyncio.wait_for(done.wait(), timeout=args.timeout)
        await asyncio.sleep(0.4)  # Let the final RTP packets reach the receiver.
        if not audio or not transcripts["agent"] or not transcripts["user"]:
            raise RuntimeError(
                f"Missing returned audio or transcripts; events={sorted(set(events))}"
            )
        output_path = args.output_dir / f"webrtc-{args.language}.wav"
        save_wav(output_path, audio)
        result = {
            "requested_language": args.language,
            "endpoint": args.endpoint,
            "input_text": args.text or QUESTIONS[args.language] if not args.input_wav else None,
            "input_wav": str(args.input_wav) if args.input_wav else None,
            "recognized_text": " ".join(transcripts["user"]),
            "reply": " ".join(transcripts["agent"]),
            "output_audio_bytes": len(audio),
            "pipeline_errors": errors,
            "output_wav": str(output_path.resolve()),
            "scope": "Real WebRTC signaling and media; synthetic input unless --input-wav supplied",
        }
        args.output_dir.mkdir(parents=True, exist_ok=True)
        (args.output_dir / f"webrtc-{args.language}.json").write_text(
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
    parser.add_argument("--language", choices=["en", "fr"], required=True)
    parser.add_argument("--endpoint", default="http://127.0.0.1:7860/api/offer")
    parser.add_argument(
        "--input-wav", type=Path, help="Optional human speech: mono 16-bit 16 kHz WAV"
    )
    parser.add_argument("--text", help="Override the synthesized question")
    parser.add_argument("--timeout", type=float, default=120)
    parser.add_argument("--output-dir", type=Path, default=Path(".speech-eval"))
    args = parser.parse_args()
    print(json.dumps(asyncio.run(verify(args)), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
