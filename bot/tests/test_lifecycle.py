"""Session outcomes, admission, and cancellation against real Pipecat workers."""

import asyncio
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from pipecat.frames.frames import EndWorkerFrame, StartFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.runner.types import RunnerArguments, SmallWebRTCRunnerArguments

import bot
import voice_pipeline
from settings import load_config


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
