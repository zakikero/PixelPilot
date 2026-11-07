"""Replay synthetic speech through the real pipeline without audio hardware.

Run with cached models and an available Ollama model, for example:
    HF_HUB_OFFLINE=1 uv run verify_runtime.py --ollama-model llama3.1:8b

This is a smoke test, not a noisy-room recognition or audible-latency benchmark.
"""

import argparse
import asyncio
import contextlib
import json
import os
import sys
import time

import numpy as np
from loguru import logger
from pipecat.frames.frames import (
    BotStoppedSpeakingFrame,
    EndWorkerFrame,
    InputAudioRawFrame,
    TTSTextFrame,
)
from pipecat.processors.frame_processor import FrameDirection
from pipecat.runner.types import RunnerArguments
from pipecat.services.kokoro.tts import KokoroTTSService
from pipecat.transports.base_input import BaseInputTransport
from pipecat.transports.base_output import BaseOutputTransport
from pipecat.transports.base_transport import BaseTransport, TransportParams

from pixelpilot.audio_filters import build_input_filter
from pixelpilot.settings import load_config
from pixelpilot.voice_pipeline import _load_in_thread, run_bot


class ReplayInput(BaseInputTransport):
    def __init__(self, params, pcm):
        super().__init__(params)
        self.pcm = pcm
        self.speech_end_at = None
        self.replay_task = None

    async def start(self, frame):
        await super().start(frame)
        await self.set_transport_ready(frame)
        self.replay_task = self.create_task(self.replay())

    async def replay(self):
        await asyncio.sleep(0.6)
        for start in range(0, len(self.pcm), 640):
            chunk = self.pcm[start : start + 640].ljust(640, b"\0")
            await self.push_audio_frame(InputAudioRawFrame(chunk, 16000, 1))
            await asyncio.sleep(0.02)
        self.speech_end_at = time.monotonic()
        for _ in range(100):
            await self.push_audio_frame(InputAudioRawFrame(bytes(640), 16000, 1))
            await asyncio.sleep(0.02)

    async def cleanup(self):
        if self.replay_task is not None:
            await self.cancel_task(self.replay_task)
        await super().cleanup()


class CaptureOutput(BaseOutputTransport):
    def __init__(self, params):
        super().__init__(params)
        self.first_audio_at = None
        self.audio_bytes = 0
        self.reply = []

        @self.event_handler("on_before_push_frame")
        async def observe(output, frame):
            if isinstance(frame, TTSTextFrame):
                self.reply.append(frame.text)
            if isinstance(frame, BotStoppedSpeakingFrame) and self.audio_bytes:
                await self.push_frame(EndWorkerFrame(), FrameDirection.UPSTREAM)

    async def start(self, frame):
        await super().start(frame)
        await self.set_transport_ready(frame)

    async def write_audio_frame(self, frame):
        if self.first_audio_at is None and any(frame.audio):
            self.first_audio_at = time.monotonic()
        self.audio_bytes += len(frame.audio)
        return True


class ReplayTransport(BaseTransport):
    def __init__(self, pcm, audio_filter=None):
        super().__init__()
        params = TransportParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            audio_out_auto_silence=False,
            audio_in_filter=audio_filter,
        )
        self.source = ReplayInput(params, pcm)
        self.sink = CaptureOutput(params)
        if audio_filter is not None:
            audio_filter.bind_processor(self.source)

    def input(self):
        return self.source

    def output(self):
        return self.sink


async def verify(config):
    fixture = await _load_in_thread(
        lambda: KokoroTTSService(settings=KokoroTTSService.Settings(**config["kokoro"]))
    )
    try:
        samples, rate = await asyncio.to_thread(
            fixture._kokoro.create,
            "Hey Sea Wolf, give me one quick tip for playing Pac Man.",
            voice=config["kokoro"]["voice"],
            lang="en-us",
        )
        # Use Pipecat's existing resampler to feed 16 kHz signed PCM input.
        pcm = await fixture._resampler.resample(
            (samples * 32767).astype(np.int16).tobytes(), rate, 16000
        )
    finally:
        await fixture.cleanup()
    del fixture

    transport = ReplayTransport(pcm, build_input_filter(config["audio"], "webrtc"))
    gaps = []

    async def monitor_loop():
        previous = time.monotonic()
        while True:
            await asyncio.sleep(0.02)
            now = time.monotonic()
            gaps.append(now - previous)
            previous = now

    monitor = asyncio.create_task(monitor_loop())
    started = time.monotonic()
    try:
        await asyncio.wait_for(run_bot(transport, RunnerArguments(), config), timeout=180)
    finally:
        monitor.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await monitor
    speech_end, first_audio = transport.source.speech_end_at, transport.sink.first_audio_at
    if speech_end is None or first_audio is None or not transport.sink.reply:
        raise RuntimeError("The synthetic turn did not produce a spoken response")
    return {
        "whisper_model": config["whisper"]["model"],
        "ollama_model": config["ollama"]["model"],
        "input_seconds": round(len(pcm) / 32000, 3),
        "response_start_ms_software_estimate": round((first_audio - speech_end) * 1000, 1),
        "largest_event_loop_tick_ms": round(max(gaps) * 1000, 1),
        "session_seconds_including_model_loading": round(time.monotonic() - started, 3),
        "output_audio_bytes": transport.sink.audio_bytes,
        "reply": " ".join(transport.sink.reply),
        "scope": "One synthetic in-memory turn; excludes physical devices and WebRTC media",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", choices=["standard", "compact"], default="standard")
    parser.add_argument("--ollama-model", help="Test an already installed model")
    parser.add_argument(
        "--skip-wake", action="store_true", help="Isolate cascade performance from wake recognition"
    )
    args = parser.parse_args()
    os.environ["PIXELPILOT_PROFILE"] = args.profile
    config = load_config()
    if args.ollama_model:
        config["ollama"]["model"] = args.ollama_model
    if args.skip_wake:
        config["wake"]["enabled"] = False
    config["logging"]["log_conversations"] = True
    logger.remove()
    logger.add(sys.stderr, level=os.getenv("LOG_LEVEL", "INFO"))
    print(json.dumps(asyncio.run(verify(config)), indent=2))


if __name__ == "__main__":
    main()
