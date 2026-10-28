# Copyright (c) 2024-2026, Daily
# SPDX-License-Identifier: BSD 2-Clause License

"""Small compatibility adapters for the pinned Pipecat 1.12.0 services.

Whisper's lazy segment iterator must run with transcribe() off the event loop.
Ollama needs explicit client limits and a deadline over the entire streamed turn.
Recheck these overrides before changing the Pipecat pin.
"""

import asyncio
import ctypes
import os
import sys
from collections.abc import AsyncGenerator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, cast

import httpx
import numpy as np
from loguru import logger
from openai import AsyncOpenAI
from pipecat.frames.frames import Frame, InputAudioRawFrame, TranscriptionFrame
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.frame_processor import FrameDirection
from pipecat.services.ollama.llm import OLLamaLLMService
from pipecat.services.whisper.stt import WhisperSTTService
from pipecat.transcriptions.language import Language
from pipecat.utils.time import time_now_iso8601
from pipecat.utils.types import assert_given

from history import trim_history

_CUBLAS = "cublas64_12.dll" if sys.platform == "win32" else "libcublas.so.12"


def load_cuda_libraries(required: bool) -> None:
    """Expose cuBLAS/cuDNN from the `cuda` extra before CTranslate2 needs them.

    CTranslate2 opens them by name at the first transcription, and the wheels are
    not on the loader's search path. Libraries loaded here, or installed system-wide,
    satisfy that lookup. `required` fails at startup instead of on the first turn.
    """
    try:
        import nvidia  # pyright: ignore[reportMissingImports]

        roots = [Path(path) for path in nvidia.__path__]
    except ImportError:
        roots = []
    if sys.platform == "win32":
        for directory in (d for root in roots for d in root.glob("cu*/bin")):
            os.add_dll_directory(str(directory))
    else:
        # cuDNN's sub-libraries depend on each other; retry until no progress.
        pending = [lib for root in roots for lib in root.glob("cu*/lib/lib*.so.*")]
        while pending:
            failed = []
            for library in pending:
                try:
                    ctypes.CDLL(str(library), mode=ctypes.RTLD_GLOBAL)
                except OSError:
                    failed.append(library)
            if len(failed) == len(pending):
                break
            pending = failed
    if required:
        try:
            ctypes.CDLL(_CUBLAS)
        except OSError as error:
            raise RuntimeError(
                "Whisper device 'cuda' needs CUDA 12 libraries: run with `uv run --extra cuda`, "
                "or set whisper.device: cpu and compute_type: int8"
            ) from error


class ThreadedWhisperSTTService(WhisperSTTService):
    """Serialize inference, including lazy decoding, on one dedicated thread."""

    def __init__(self, *, max_segment_secs: float, max_pending_segments: int, **kwargs):
        if kwargs.get("device") in {"cuda", "auto"}:
            load_cuda_libraries(required=kwargs["device"] == "cuda")
        super().__init__(**kwargs)
        self._max_segment_secs = max_segment_secs
        self._segment_queue = asyncio.Queue(maxsize=max_pending_segments)
        self._inference_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="whisper")
        self._pending_text: list[str] = []
        self._coalesced_segments = 0
        self._max_coalesced_segments = max_pending_segments + 1

    def _transcribe(self, audio: bytes, language, hotwords, initial_prompt, threshold) -> str:
        if self._model is None:
            raise RuntimeError("Whisper model not available")
        audio_float = np.frombuffer(audio, dtype=np.int16).astype(np.float32) / 32768.0
        segments, _ = self._model.transcribe(
            audio_float, language=language, hotwords=hotwords, initial_prompt=initial_prompt
        )
        # Faster Whisper does most of its inference while this generator is consumed.
        return "".join(
            f"{segment.text} "
            for segment in segments
            if threshold is None or segment.no_speech_prob < threshold
        )

    async def run_stt(self, audio: bytes) -> AsyncGenerator[Frame, None]:
        language = cast(Language | None, assert_given(self._settings.language))
        await self.start_processing_metrics()
        try:
            text = await asyncio.get_running_loop().run_in_executor(
                self._inference_executor,
                self._transcribe,
                audio,
                language,
                assert_given(self._settings.hotwords),
                assert_given(self._settings.initial_prompt),
                assert_given(self._settings.no_speech_prob),
            )
        except BaseException:
            self._pending_text.clear()
            self._coalesced_segments = 0
            raise
        finally:
            await self.stop_processing_metrics()
        self._coalesced_segments += 1
        if text:
            self._pending_text.append(text)
        # Slow decoding can leave both a wake phrase and its following question
        # queued. Emit them together instead of answering the wake phrase alone
        # and letting its inactivity window expire before the question arrives.
        # Ignore the graceful-stop sentinel and bound coalescing during steady input.
        # asyncio.Queue's concrete deque is intentionally inspected without
        # removing/reinserting work or disturbing Queue.join() accounting.
        backlog = any(segment is not None for segment in cast(Any, self._segment_queue)._queue)
        if (
            backlog or self._user_speaking
        ) and self._coalesced_segments < self._max_coalesced_segments:
            return
        text = "".join(self._pending_text)
        self._pending_text.clear()
        self._coalesced_segments = 0
        if text:
            await self._handle_transcription(text, True, language)
            yield TranscriptionFrame(text, self._user_id, time_now_iso8601(), language)

    async def _handle_user_stopped_speaking(self, frame):
        if self._segment_queue.full():
            self._audio_buffer.clear()
            self._user_speaking = False
            await self.push_error(
                "Whisper cannot keep up: pending speech segment limit reached",
                force_treat_as_permanent=True,
            )
            return
        await super()._handle_user_stopped_speaking(frame)

    async def process_audio_frame(self, frame: InputAudioRawFrame, direction: FrameDirection):
        if not self.is_usable:
            self._audio_buffer.clear()
            return
        limit = int(self._max_segment_secs * self.sample_rate * 2)
        if self._user_speaking and len(self._audio_buffer) + len(frame.audio) > limit:
            self._audio_buffer.clear()
            self._user_speaking = False
            await self.push_error(
                f"Speech exceeded the {self._max_segment_secs:g}s segment limit",
                force_treat_as_permanent=True,
            )
            return
        await super().process_audio_frame(frame, direction)

    async def cleanup(self):
        try:
            await super().cleanup()
        finally:
            # Cancellation does not stop CTranslate2. Join it before admitting a new
            # session; joining in a thread keeps signaling and HTTP responsive.
            await asyncio.to_thread(
                self._inference_executor.shutdown, wait=True, cancel_futures=True
            )
            self._model = None
            self._pending_text.clear()


class BoundedOllamaLLMService(OLLamaLLMService):
    """Use one SDK retry budget and never replay a partially streamed answer."""

    def __init__(self, *, limits: dict[str, Any], history: dict[str, Any], **kwargs):
        self._limits = limits
        self._history_limits = history
        super().__init__(retry_on_timeout=False, **kwargs)

    def create_client(self, base_url=None, **kwargs):
        timeout = httpx.Timeout(
            self._limits["read_timeout_secs"], connect=self._limits["connect_timeout_secs"]
        )
        return AsyncOpenAI(
            api_key="ollama",
            base_url=base_url,
            timeout=timeout,
            max_retries=self._limits["max_retries"],
            http_client=httpx.AsyncClient(
                timeout=timeout,
                limits=httpx.Limits(max_connections=2, max_keepalive_connections=1),
            ),
        )

    async def _process_context(self, context: LLMContext):
        removed = trim_history(context, **self._history_limits)
        if removed:
            logger.debug("Discarded {} old context messages", removed)
        async with asyncio.timeout(self._limits["turn_timeout_secs"]):
            await super()._process_context(context)

    async def cleanup(self):
        try:
            await super().cleanup()
        finally:
            await self._client.close()


async def check_ollama(config: dict[str, Any]) -> None:
    """Fail before model allocation if the configured server/model is unavailable.

    This checks model inventory, not inference readiness or model loading time.
    """
    async with httpx.AsyncClient(timeout=config["connect_timeout_secs"]) as client:
        try:
            response = await client.get(f"{config['host']}/models")
            response.raise_for_status()
            models = {entry["id"] for entry in response.json()["data"]}
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
            raise RuntimeError(
                "Ollama preflight failed; check its URL and server availability"
            ) from error
    model = config["model"]
    if model not in models and f"{model}:latest" not in models:
        raise RuntimeError(f"Ollama model '{model}' is missing; run: ollama pull {model}")
