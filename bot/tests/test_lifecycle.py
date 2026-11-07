"""Session outcomes, admission, and cancellation against real Pipecat workers."""

import asyncio
import threading
import unittest
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock, patch

from pipecat.frames.frames import EndWorkerFrame, StartFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.runner.types import RunnerArguments, SmallWebRTCRunnerArguments
from pipecat.transports.base_transport import TransportParams
from pipecat.transports.smallwebrtc.transport import SmallWebRTCTransport
from pipecat.utils.base_object import BaseObject

from pixelpilot import cli as bot
from pixelpilot import voice_pipeline
from pixelpilot.settings import load_config


class FinishOnStart(FrameProcessor):
    def __init__(self, permanent=False):
        super().__init__()
        self.permanent = permanent

    async def process_frame(self, frame, direction):
        await super().process_frame(frame, direction)
        await self.push_frame(frame, direction)
        if isinstance(frame, StartFrame):
            if self.permanent:
                await self.push_error("injected permanent failure", force_treat_as_permanent=True)
            else:
                await self.push_frame(EndWorkerFrame(), FrameDirection.UPSTREAM)


class WorkerLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def test_permanent_error_is_raised_after_pipeline_cleanup(self):
        processor = FinishOnStart(permanent=True)
        pipeline = Pipeline([processor])
        with (
            patch.object(voice_pipeline, "check_ollama", new_callable=AsyncMock),
            patch.object(voice_pipeline, "warm_ollama", new_callable=AsyncMock),
            patch.object(
                voice_pipeline, "create_pipeline", new_callable=AsyncMock, return_value=pipeline
            ),
            self.assertRaisesRegex(voice_pipeline.SessionFailedError, "injected permanent failure"),
        ):
            await asyncio.wait_for(
                voice_pipeline.run_bot(Mock(), RunnerArguments(), load_config()), timeout=5
            )

    async def test_deliberate_session_end_succeeds(self):
        pipeline = Pipeline([FinishOnStart()])
        with (
            patch.object(voice_pipeline, "check_ollama", new_callable=AsyncMock),
            patch.object(voice_pipeline, "warm_ollama", new_callable=AsyncMock),
            patch.object(
                voice_pipeline, "create_pipeline", new_callable=AsyncMock, return_value=pipeline
            ),
        ):
            await asyncio.wait_for(
                voice_pipeline.run_bot(Mock(), RunnerArguments(), load_config()), timeout=5
            )

    async def test_loading_cancellation_waits_for_and_cleans_the_model(self):
        entered, release = threading.Event(), threading.Event()
        loaded = SimpleNamespace(cleanup=AsyncMock())

        def factory():
            entered.set()
            release.wait(timeout=5)
            return loaded

        task = asyncio.create_task(voice_pipeline._load_in_thread(factory))
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait, 2))
            task.cancel()
            await asyncio.sleep(0.02)
            self.assertFalse(task.done())
        finally:
            release.set()
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=2)
        loaded.cleanup.assert_awaited_once()


class EventTransport:
    """Expose the same event registration surface as the WebRTC transport."""

    def __init__(self):
        self.handlers = {}

    def event_handler(self, event):
        def register(handler):
            self.handlers[event] = handler
            return handler

        return register

    async def disconnect(self):
        await self.handlers["on_client_disconnected"](self, None)


class EventConnection(BaseObject):
    """Use real transport callback dispatch without an ICE socket or model."""

    def __init__(self):
        super().__init__()
        self.pc = SimpleNamespace(connectionState="new")
        for event in ("connected", "disconnected", "closed", "app-message"):
            self._register_event_handler(event)

    async def close(self):
        self.pc.connectionState = "closed"
        await self._call_event_handler("closed")


class StartupDisconnectTests(unittest.IsolatedAsyncioTestCase):
    @staticmethod
    def arguments(connection=None):
        return SmallWebRTCRunnerArguments(webrtc_connection=connection or Mock())

    async def test_peer_closed_before_session_start_does_not_allocate_models(self):
        for state in ("closed", "failed"):
            with self.subTest(state=state):
                connection = SimpleNamespace(pc=SimpleNamespace(connectionState=state))
                with patch.object(voice_pipeline, "_prepare_session_pipeline") as prepare:
                    await voice_pipeline.run_bot(Mock(), self.arguments(connection), load_config())
                prepare.assert_not_called()

    async def test_disconnect_during_native_load_waits_for_and_cleans_the_model(self):
        transport: Any = EventTransport()
        entered, release = threading.Event(), threading.Event()
        loaded = SimpleNamespace(cleanup=AsyncMock())
        warm_finished = asyncio.Event()

        def factory():
            entered.set()
            release.wait(timeout=5)
            return loaded

        async def loading(*args):
            return await voice_pipeline._load_in_thread(factory)

        async def warming(*args):
            try:
                await asyncio.Event().wait()
            finally:
                warm_finished.set()

        with (
            patch.object(voice_pipeline, "check_ollama", new_callable=AsyncMock),
            patch.object(voice_pipeline, "warm_ollama", side_effect=warming),
            patch.object(voice_pipeline, "create_pipeline", side_effect=loading),
            patch.object(voice_pipeline, "WorkerRunner") as runner,
        ):
            task = asyncio.create_task(
                voice_pipeline.run_bot(transport, self.arguments(), load_config())
            )
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 2))
                await transport.disconnect()
                await transport.disconnect()  # Duplicate events must not cancel cleanup again.
                await asyncio.sleep(0.02)
                self.assertFalse(task.done())
                loaded.cleanup.assert_not_awaited()
            finally:
                release.set()
            await asyncio.wait_for(task, timeout=2)
            loaded.cleanup.assert_awaited_once()
            self.assertTrue(warm_finished.is_set())
            runner.assert_not_called()

    async def test_disconnect_during_warmup_cleans_the_prepared_pipeline(self):
        connection: Any = EventConnection()
        transport = SmallWebRTCTransport(connection, TransportParams())
        warming_started, warm_finished, prepared = (
            asyncio.Event(),
            asyncio.Event(),
            asyncio.Event(),
        )
        pipeline = SimpleNamespace(cleanup=AsyncMock())

        async def loading(*args):
            prepared.set()
            return pipeline

        async def warming(*args):
            warming_started.set()
            try:
                await asyncio.Event().wait()
            finally:
                await asyncio.sleep(0.02)
                warm_finished.set()

        with (
            patch.object(voice_pipeline, "check_ollama", new_callable=AsyncMock),
            patch.object(voice_pipeline, "warm_ollama", side_effect=warming),
            patch.object(voice_pipeline, "create_pipeline", side_effect=loading),
            patch.object(voice_pipeline, "WorkerRunner") as runner,
        ):
            task = asyncio.create_task(
                voice_pipeline.run_bot(transport, self.arguments(connection), load_config())
            )
            await asyncio.wait_for(prepared.wait(), timeout=2)
            await asyncio.wait_for(warming_started.wait(), timeout=2)
            await connection.close()
            await asyncio.wait_for(task, timeout=2)
            pipeline.cleanup.assert_awaited_once()
            self.assertTrue(warm_finished.is_set())
            runner.assert_not_called()

    async def test_disconnect_during_runner_attachment_is_retained_when_run_starts(self):
        transport: Any = EventTransport()

        class ForwardOnly(FrameProcessor):
            async def process_frame(self, frame, direction):
                await super().process_frame(frame, direction)
                await self.push_frame(frame, direction)

        pipeline = Pipeline([ForwardOnly()])
        original_attach = voice_pipeline.PipelineWorker.attach

        async def attach_then_disconnect(worker, *args, **kwargs):
            await original_attach(worker, *args, **kwargs)
            await transport.disconnect()

        with (
            patch.object(voice_pipeline, "check_ollama", new_callable=AsyncMock),
            patch.object(voice_pipeline, "warm_ollama", new_callable=AsyncMock),
            patch.object(
                voice_pipeline, "create_pipeline", new_callable=AsyncMock, return_value=pipeline
            ),
            patch.object(voice_pipeline.PipelineWorker, "attach", new=attach_then_disconnect),
        ):
            # The pipeline otherwise keeps running. A cancellation lost by
            # WorkerRunner.run() would leave this conversation and its slot alive.
            await asyncio.wait_for(
                voice_pipeline.run_bot(transport, self.arguments(), load_config()), timeout=5
            )


class PipelineOwnershipTests(unittest.IsolatedAsyncioTestCase):
    async def test_worker_constructor_failure_cleans_native_processors_once(self):
        processor = FrameProcessor()
        processor.cleanup = AsyncMock(wraps=processor.cleanup)
        pipeline = voice_pipeline.SessionPipeline([processor])
        with (
            patch.object(voice_pipeline, "check_ollama", new_callable=AsyncMock),
            patch.object(voice_pipeline, "warm_ollama", new_callable=AsyncMock),
            patch.object(
                voice_pipeline, "create_pipeline", new_callable=AsyncMock, return_value=pipeline
            ),
            patch.object(voice_pipeline, "PipelineWorker", side_effect=RuntimeError("constructor")),
            self.assertRaisesRegex(RuntimeError, "constructor"),
        ):
            await voice_pipeline.run_bot(Mock(), RunnerArguments(), load_config())
        await pipeline.cleanup()  # Fallback cleanup remains safe after worker ownership.
        processor.cleanup.assert_awaited_once()

    async def test_worker_setup_failure_is_reported_and_cleans_native_processors_once(self):
        processor = FrameProcessor()
        processor.cleanup = AsyncMock(wraps=processor.cleanup)
        pipeline = voice_pipeline.SessionPipeline([processor])
        with (
            patch.object(voice_pipeline, "check_ollama", new_callable=AsyncMock),
            patch.object(voice_pipeline, "warm_ollama", new_callable=AsyncMock),
            patch.object(
                voice_pipeline, "create_pipeline", new_callable=AsyncMock, return_value=pipeline
            ),
            patch.object(
                voice_pipeline.PipelineWorker,
                "_setup",
                new_callable=AsyncMock,
                side_effect=RuntimeError("injected worker setup failure"),
            ),
            self.assertRaisesRegex(voice_pipeline.SessionFailedError, "startup"),
        ):
            await asyncio.wait_for(
                voice_pipeline.run_bot(Mock(), RunnerArguments(), load_config()), timeout=5
            )
        processor.cleanup.assert_awaited_once()


class AdmissionTests(unittest.IsolatedAsyncioTestCase):
    async def test_second_connection_cannot_allocate_models_and_slot_is_reusable(self):
        entered, release = asyncio.Event(), asyncio.Event()

        async def running(*args):
            entered.set()
            await release.wait()

        def peer():
            connection = SimpleNamespace(disconnect=AsyncMock(), send_app_message=Mock())
            return SmallWebRTCRunnerArguments(webrtc_connection=connection)

        first, second, third = peer(), peer(), peer()
        with (
            patch("pipecat.transports.smallwebrtc.transport.SmallWebRTCTransport"),
            patch.object(bot, "configure_logging"),
            patch.object(bot, "run_bot", side_effect=running) as run,
        ):
            pending = asyncio.create_task(bot.bot(first))
            try:
                await asyncio.wait_for(entered.wait(), timeout=2)
                await asyncio.wait_for(bot.bot(second), timeout=2)
                self.assertEqual(run.await_count, 1)
                second.webrtc_connection.disconnect.assert_awaited_once()
                self.assertEqual(
                    second.webrtc_connection.send_app_message.call_args.args[0]["type"], "busy"
                )
            finally:
                release.set()
                await pending
            await bot.bot(third)
            self.assertEqual(run.await_count, 2)
