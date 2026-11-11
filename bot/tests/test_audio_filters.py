"""Filter selection, explicit enrollment, PCM streaming and native-work ownership."""

import asyncio
import importlib.util
import tempfile
import threading
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import numpy as np
from pipecat.frames.frames import FilterEnableFrame

from pixelpilot.audio_filters import GuardedAudioFilter, SpeakerIsolationFilter, build_input_filter
from pixelpilot.settings import load_config

HAS_RNNOISE = importlib.util.find_spec("pyrnnoise") is not None
HAS_VOXLOCK = importlib.util.find_spec("voxlock") is not None


class FilterChoiceTests(unittest.TestCase):
    def setUp(self):
        self.audio = load_config()["audio"]

    def test_browser_auto_preserves_native_capture_processing(self):
        self.assertIsNone(build_input_filter(self.audio, "webrtc"))

    def test_disabled_legacy_local_filter_is_preserved(self):
        self.audio["noise_reduction"] = False
        self.assertIsNone(build_input_filter(self.audio, "local"))

    def test_explicit_bypass_applies_to_both_transports(self):
        self.audio["input_filter"] = "none"
        for transport in ("webrtc", "local"):
            self.assertIsNone(build_input_filter(self.audio, transport))

    @unittest.skipUnless(HAS_RNNOISE, "Requires --extra denoise")
    def test_rnnoise_can_be_selected_for_browser_without_a_local_transport(self):
        self.audio["input_filter"] = "rnnoise"
        self.assertIsNotNone(build_input_filter(self.audio, "webrtc"))

    def test_missing_optional_filter_has_actionable_installation_error(self):
        for selection, extra in (("rnnoise", "denoise"), ("voxlock", "isolation")):
            with self.subTest(selection=selection):
                self.audio["input_filter"] = selection
                with patch("pixelpilot.audio_filters.importlib.util.find_spec", return_value=None):
                    with self.assertRaisesRegex(RuntimeError, f"--extra {extra}"):
                        build_input_filter(self.audio, "webrtc")

    def test_missing_reference_cannot_silently_auto_enroll_a_bystander(self):
        self.audio["input_filter"] = "voxlock"
        with patch("pixelpilot.audio_filters.importlib.util.find_spec", return_value=object()):
            with self.assertRaisesRegex(ValueError, "speaker_sample"):
                build_input_filter(self.audio, "webrtc")


@unittest.skipUnless(HAS_RNNOISE, "Requires --extra denoise")
class RNNoiseLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def test_selected_filter_cannot_silently_bypass_failed_initialization(self):
        audio = dict(load_config()["audio"], input_filter="rnnoise")
        selected = build_input_filter(audio, "webrtc")
        assert selected is not None
        with patch(
            "pipecat.audio.filters.rnnoise_filter.RNNoise", side_effect=RuntimeError("engine")
        ):
            with self.assertRaisesRegex(RuntimeError, "failed to initialize"):
                await selected.start(16000)
        await selected.stop()


class RuntimeFilterFailureTests(unittest.IsolatedAsyncioTestCase):
    async def test_filter_failure_is_reported_once_as_a_terminal_pipeline_error(self):
        delegate = Mock(filter=AsyncMock(side_effect=RuntimeError("native engine")))
        processor = Mock(push_error=AsyncMock())
        guarded = GuardedAudioFilter(delegate)
        guarded.bind_processor(processor)
        self.assertEqual(await guarded.filter(b"input"), b"")
        self.assertEqual(await guarded.filter(b"more input"), b"")
        delegate.filter.assert_awaited_once()
        processor.push_error.assert_awaited_once()
        reported = processor.push_error.await_args
        assert reported is not None
        self.assertTrue(reported.kwargs["force_treat_as_permanent"])

    async def test_cancellation_is_propagated_without_becoming_a_filter_failure(self):
        delegate = Mock(filter=AsyncMock(side_effect=asyncio.CancelledError()))
        processor = Mock(push_error=AsyncMock())
        guarded = GuardedAudioFilter(delegate)
        guarded.bind_processor(processor)
        with self.assertRaises(asyncio.CancelledError):
            await guarded.filter(b"input")
        processor.push_error.assert_not_awaited()


@unittest.skipUnless(HAS_VOXLOCK, "Requires --extra isolation")
class IsolationLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.sample = Path(self.directory.name) / "reference.wav"
        self.write_sample(3.2)
        self.filter = SpeakerIsolationFilter(self.sample)
        self.addAsyncCleanup(self.filter.stop)

    def write_sample(self, seconds, silent=False):
        samples = np.zeros(int(16000 * seconds), dtype=np.int16)
        if not silent:
            samples = (np.sin(np.arange(len(samples)) * 2 * np.pi * 220 / 16000) * 3000).astype(
                np.int16
            )
        with wave.open(str(self.sample), "wb") as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(16000)
            audio.writeframes(samples.tobytes())

    async def test_load_enrollment_and_streaming_use_a_worker_thread(self):
        thread_ids = []

        class Backend:
            def __init__(self, *args, **kwargs):
                thread_ids.append(threading.get_ident())

            def stream(self, reference):
                thread_ids.append(threading.get_ident())
                return self

            def push(self, samples):
                thread_ids.append(threading.get_ident())
                return samples

        with patch("voxlock.VoxLock", Backend):
            await self.filter.start(16000)
            chunk = np.full(320, 1000, dtype=np.int16).tobytes()
            for _ in range(3):
                self.assertEqual(await self.filter.filter(chunk), b"")
            output = await self.filter.filter(chunk)
        self.assertEqual(len(output), 1280 * 2)
        self.assertTrue(np.all(np.frombuffer(output, dtype=np.int16) >= 999))
        self.assertEqual(len(set(thread_ids)), 1)
        self.assertNotEqual(thread_ids[0], threading.get_ident())

    async def test_reference_is_validated_before_model_download(self):
        for seconds, silent in ((1.0, False), (31.0, False), (3.2, True)):
            with self.subTest(seconds=seconds, silent=silent):
                self.write_sample(seconds, silent=silent)
                selected = SpeakerIsolationFilter(self.sample)
                with patch("voxlock.VoxLock") as backend:
                    with self.assertRaisesRegex(ValueError, "speaker_sample"):
                        await selected.start(16000)
                backend.assert_not_called()
                await selected.stop()

    async def test_streaming_resamples_48khz_mono_back_to_the_input_rate(self):
        backend = Mock()
        backend.stream.return_value = SimpleNamespace(push=lambda samples: samples)
        with patch("voxlock.VoxLock", return_value=backend):
            await self.filter.start(48000)
        frame = np.full(960, 1000, dtype=np.int16).tobytes()
        output = b"".join([await self.filter.filter(frame) for _ in range(50)])
        self.assertGreater(len(output), int(48000 * 2 * 0.8))
        self.assertLessEqual(len(output), 48000 * 2)
        self.assertEqual(len(output) % 2, 0)

    async def test_cancelling_a_native_filter_does_not_release_its_state_early(self):
        entered, release = threading.Event(), threading.Event()

        def push(samples):
            entered.set()
            release.wait(timeout=5)
            return samples

        backend = Mock()
        backend.stream.return_value = SimpleNamespace(push=push)
        with patch("voxlock.VoxLock", return_value=backend):
            await self.filter.start(16000)
        processing = asyncio.create_task(self.filter.filter(bytes(2560)))
        cleanup = None
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait, 2))
            processing.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await processing
            cleanup = asyncio.create_task(self.filter.stop())
            await asyncio.sleep(0.02)
            self.assertFalse(cleanup.done())
            self.assertIsNotNone(self.filter._stream)
        finally:
            release.set()
        assert cleanup is not None
        await asyncio.wait_for(cleanup, timeout=2)
        self.assertIsNone(self.filter._stream)

    async def test_cancelling_setup_waits_for_native_loading(self):
        entered, release = threading.Event(), threading.Event()

        def load(*args, **kwargs):
            entered.set()
            release.wait(timeout=5)
            return Mock()

        with patch("voxlock.VoxLock", side_effect=load):
            pending = asyncio.create_task(self.filter.start(16000))
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 2))
                pending.cancel()
                await asyncio.sleep(0.02)
                self.assertFalse(pending.done())
            finally:
                release.set()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(pending, timeout=2)
        self.assertIsNone(self.filter._model)

    async def test_disabling_then_enabling_resets_the_old_stream(self):
        backend = Mock()
        backend.stream.side_effect = lambda reference: SimpleNamespace(push=lambda samples: samples)
        with patch("voxlock.VoxLock", return_value=backend):
            await self.filter.start(16000)
        first_stream = self.filter._stream
        await self.filter.process_frame(FilterEnableFrame(False))
        self.assertEqual(await self.filter.filter(b"\1\0"), b"\1\0")
        await self.filter.process_frame(FilterEnableFrame(True))
        self.assertIsNot(self.filter._stream, first_stream)
        self.assertEqual(backend.stream.call_count, 2)

    async def test_each_filter_has_independent_enrollment_and_stopped_filters_fail(self):
        backend = Mock()
        backend.stream.side_effect = lambda reference: SimpleNamespace(push=lambda samples: samples)
        other = SpeakerIsolationFilter(self.sample)
        try:
            with patch("voxlock.VoxLock", return_value=backend):
                await self.filter.start(16000)
                await other.start(16000)
            self.assertIsNot(self.filter._stream, other._stream)
            await self.filter.stop()
            with self.assertRaisesRegex(RuntimeError, "stopped"):
                await self.filter.filter(bytes(2560))
        finally:
            await other.stop()
