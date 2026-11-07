"""Explicit input-filter choices for both transports, before VAD and Whisper.

VoxLock uses its pinned public core API rather than automatic crowd enrollment.
All its model loading, resampling, enrollment and inference run on one owned
thread. Cleanup joins native work before releasing a session's speaker state.
"""

import asyncio
import importlib.util
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Literal

import numpy as np
from pipecat.audio.filters.base_audio_filter import BaseAudioFilter
from pipecat.frames.frames import FilterControlFrame, FilterEnableFrame
from pipecat.processors.frame_processor import FrameProcessor

from .settings import BOT_DIR


class GuardedAudioFilter(BaseAudioFilter):
    """Turn runtime filter failures into pipeline errors instead of a dead microphone task."""

    def __init__(self, delegate: BaseAudioFilter):
        self._delegate = delegate
        self._processor: FrameProcessor | None = None
        self._failed = False

    def bind_processor(self, processor: FrameProcessor):
        self._processor = processor

    async def start(self, sample_rate: int):
        await self._delegate.start(sample_rate)

    async def stop(self):
        try:
            await self._delegate.stop()
        finally:
            self._processor = None

    async def process_frame(self, frame: FilterControlFrame):
        await self._delegate.process_frame(frame)

    async def filter(self, audio: bytes) -> bytes:
        if self._failed:
            return b""
        try:
            return await self._delegate.filter(audio)
        except Exception as error:
            self._failed = True
            if self._processor is None:
                raise
            await self._processor.push_error(
                "Configured input audio filter failed",
                exception=error,
                force_treat_as_permanent=True,
            )
            return b""


class SpeakerIsolationFilter(BaseAudioFilter):
    """Keep the reference speaker; require explicit enrollment for every player."""

    def __init__(self, sample_path: Path, *, model_dir=None, chunk_ms=80, threads=2):
        self._sample_path = sample_path
        self._model_dir = model_dir
        self._chunk_size = chunk_ms * 16
        self._threads = threads
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="speaker-isolation")
        self._closed = False
        self._enabled = True
        self._model: Any = None
        self._stream: Any = None
        self._reference: Any = None
        self._to_model: Any = None
        self._from_model: Any = None
        self._pending = np.zeros(0, dtype=np.float32)
        self._sample_rate = 0

    def _load(self, sample_rate: int):
        import soundfile as sf
        import voxlock

        # Validate before downloading or allocating the isolation model.
        info = sf.info(str(self._sample_path))
        if not 3 <= info.duration <= 30:
            raise ValueError(
                "audio.speaker_sample must contain 3–30 seconds of clean player speech"
            )
        self._reference = voxlock.load_audio(str(self._sample_path))
        if not np.isfinite(self._reference).all() or not np.any(self._reference):
            raise ValueError("audio.speaker_sample contains silence or non-finite audio")
        self._model = voxlock.VoxLock(self._model_dir, precision="int8", threads=self._threads)
        self._sample_rate = sample_rate
        self._reset()

    def _reset(self):
        import soxr

        assert self._model is not None and self._reference is not None
        self._stream = self._model.stream(self._reference)
        self._to_model = self._from_model = None
        if self._sample_rate != 16000:
            self._to_model = soxr.ResampleStream(self._sample_rate, 16000, 1, dtype="float32")
            self._from_model = soxr.ResampleStream(16000, self._sample_rate, 1, dtype="float32")
        self._pending = np.zeros(0, dtype=np.float32)

    async def start(self, sample_rate: int):
        if sample_rate <= 0:
            raise ValueError("Speaker isolation requires a positive input sample rate")
        if self._closed:
            raise RuntimeError("Create a new speaker isolation filter for each session")
        try:
            await asyncio.get_running_loop().run_in_executor(
                self._executor, self._load, sample_rate
            )
        except BaseException:
            await self.stop()
            raise

    def _filter(self, audio: bytes) -> bytes:
        if self._stream is None:
            raise RuntimeError("Speaker isolation has not been initialized")
        samples = np.frombuffer(audio, dtype=np.int16).astype(np.float32) / 32768.0
        if self._to_model is not None:
            samples = self._to_model.resample_chunk(samples)
        self._pending = np.concatenate((self._pending, samples))
        if len(self._pending) < self._chunk_size:
            return b""
        chunk, self._pending = self._pending, np.zeros(0, dtype=np.float32)
        output = self._stream.push(chunk)
        if self._from_model is not None:
            output = self._from_model.resample_chunk(output)
        return (np.clip(output, -1, 1) * 32767).astype(np.int16).tobytes()

    async def filter(self, audio: bytes) -> bytes:
        if self._closed:
            raise RuntimeError("Speaker isolation session has stopped")
        if not self._enabled:
            return audio
        return await asyncio.get_running_loop().run_in_executor(self._executor, self._filter, audio)

    async def process_frame(self, frame: FilterControlFrame):
        if isinstance(frame, FilterEnableFrame) and frame.enable != self._enabled:
            if frame.enable:
                # Discard old resampler buffers/LSTM state after a bypass interval.
                await asyncio.get_running_loop().run_in_executor(self._executor, self._reset)
            self._enabled = frame.enable

    async def stop(self):
        self._closed = True
        # Cancelling an await cannot kill an ONNX call. Keep its state alive until
        # the worker finishes, including when setup was cancelled during loading.
        await asyncio.to_thread(self._executor.shutdown, wait=True, cancel_futures=True)
        self._stream = self._model = self._reference = None
        self._to_model = self._from_model = None
        self._pending = np.zeros(0, dtype=np.float32)


def build_input_filter(
    audio: dict[str, Any], transport: Literal["local", "webrtc"]
) -> GuardedAudioFilter | None:
    """Preserve legacy local filtering, with explicit cross-transport overrides."""
    selection = audio["input_filter"]
    if selection == "auto":
        selection = "rnnoise" if transport == "local" and audio["noise_reduction"] else "none"
    if selection == "none":
        return None
    if selection == "rnnoise":
        if importlib.util.find_spec("pyrnnoise") is None:
            raise RuntimeError("RNNoise requires: uv run --extra denoise bot.py")
        from pipecat.audio.filters.rnnoise_filter import RNNoiseFilter

        class RequiredRNNoiseFilter(RNNoiseFilter):
            async def start(self, sample_rate: int):
                await super().start(sample_rate)
                if not self._rnnoise_ready:
                    raise RuntimeError(
                        "Configured RNNoise failed to initialize; input is not filtered"
                    )

        return GuardedAudioFilter(RequiredRNNoiseFilter())
    if selection == "voxlock":
        if importlib.util.find_spec("voxlock") is None:
            raise RuntimeError("Voice isolation requires: uv run --extra isolation bot.py")
        sample = audio.get("speaker_sample")
        if not sample:
            raise ValueError("audio.speaker_sample is required for voice isolation")
        path = Path(sample).expanduser()
        if not path.is_absolute():
            path = BOT_DIR / path
        if not path.is_file():
            raise ValueError(f"audio.speaker_sample does not exist: {path}")
        model_dir = audio.get("isolation_model_dir")
        if model_dir:
            directory = Path(model_dir).expanduser()
            model_dir = str(directory if directory.is_absolute() else BOT_DIR / directory)
        return GuardedAudioFilter(
            SpeakerIsolationFilter(
                path,
                model_dir=model_dir,
                chunk_ms=audio["isolation_chunk_ms"],
                threads=audio["isolation_threads"],
            )
        )
    raise ValueError(f"Unsupported audio.input_filter: {selection}")
