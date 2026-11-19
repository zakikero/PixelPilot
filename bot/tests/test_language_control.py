"""Runtime language protocol and real-worker frame barriers, without native models."""

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from pipecat.adapters.schemas.tools_schema import ToolsSchema
from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    InputAudioRawFrame,
    InputTextRawFrame,
    LLMMessagesAppendFrame,
    LLMRunFrame,
    LLMUpdateSettingsFrame,
    STTUpdateSettingsFrame,
    TTSUpdateSettingsFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.services.kokoro.tts import KokoroTTSService
from pipecat.workers.runner import WorkerRunner

from pixelpilot.language_control import LanguageInputGate, RuntimeLanguageController
from pixelpilot.localization import configure_session
from pixelpilot.services import BoundedOllamaLLMService, ThreadedWhisperSTTService
from pixelpilot.settings import load_config

DOWN = FrameDirection.DOWNSTREAM


def request(code="en", *, request_id=None, kind="set-language", data=None):
    return SimpleNamespace(
        msg_id=request_id or uuid4().hex,
        type=kind,
        data={"language": code} if data is None else data,
    )


class InputGateTests(unittest.IsolatedAsyncioTestCase):
    async def test_existing_utterance_finishes_but_new_speech_is_not_admitted(self):
        gate = LanguageInputGate()
        gate.push_frame = AsyncMock()
        start = VADUserStartedSpeakingFrame(start_secs=0.2)
        stop = VADUserStoppedSpeakingFrame(stop_secs=0.2)
        audio = InputAudioRawFrame(bytes(640), 16000, 1)
        await gate.process_frame(start, DOWN)
        gate.blocked = True
        await gate.process_frame(audio, DOWN)
        await gate.process_frame(stop, DOWN)
        self.assertEqual([c.args[0] for c in gate.push_frame.await_args_list], [start, audio, stop])
        gate.push_frame.reset_mock()
        await gate.process_frame(start, DOWN)
        await gate.process_frame(audio, DOWN)
        gate.blocked = False
        await gate.process_frame(audio, DOWN)  # Never admit an already-suppressed tail.
        await gate.process_frame(stop, DOWN)
        gate.push_frame.assert_not_awaited()
        await gate.process_frame(start, DOWN)
        self.assertTrue(gate.speaking)
        gate.push_frame.assert_awaited_once_with(start, DOWN)

    async def test_control_frames_and_duplicate_vad_start_do_not_stall_the_gate(self):
        gate = LanguageInputGate()
        gate.push_frame = AsyncMock()
        await gate.process_frame(VADUserStartedSpeakingFrame(start_secs=0.2), DOWN)
        gate.blocked = True
        await gate.process_frame(VADUserStartedSpeakingFrame(start_secs=0.2), DOWN)
        await gate.process_frame(VADUserStoppedSpeakingFrame(stop_secs=0.2), DOWN)
        self.assertFalse(gate.speaking)
        gate.push_frame.reset_mock()
        for text in (
            InputTextRawFrame(text="New user input"),
            LLMMessagesAppendFrame(messages=[{"role": "user", "content": "New user input"}]),
            LLMRunFrame(),
        ):
            await gate.process_frame(text, DOWN)
        gate.push_frame.assert_not_awaited()
        marker = LLMUpdateSettingsFrame()
        await gate.process_frame(marker, DOWN)
        called = gate.push_frame.await_args
        assert called is not None
        self.assertIs(called.args[0], marker)


class SettingsService(FrameProcessor):
    """Forward real frames and apply the same settings objects as native services."""

    def __init__(self, kind, settings):
        super().__init__()
        self.kind = kind
        self.settings = settings
        self.has_pending_work = False
        self.response_language = "fr"
        self._turn_context_id = None
        self._audio_contexts = {}
        self._kokoro = SimpleNamespace(voices={"af_heart": None, "ff_siwis": None})
        self.applied = []
        self.ignore_update = False

    def language_to_service_language(self, language):
        return {"fr": "fr-fr", "en": "en-us"}.get(language.value, language.value.lower())

    async def process_frame(self, frame, direction):
        await super().process_frame(frame, direction)
        if isinstance(
            frame, (STTUpdateSettingsFrame, LLMUpdateSettingsFrame, TTSUpdateSettingsFrame)
        ):
            if frame.service is self and not self.ignore_update:
                self.settings.apply_update(frame.delta)
                if self.kind == "tts":
                    self.settings.language = str(self.settings.language).lower()
                self.applied.append(frame)
        await self.push_frame(frame, direction)


class ForwardOnly(FrameProcessor):
    async def process_frame(self, frame, direction):
        await super().process_frame(frame, direction)
        await self.push_frame(frame, direction)


class RuntimeLanguageTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.config = configure_session(load_config(), {"language": "fr"})
        self.gate = LanguageInputGate()
        self.stt = SettingsService("stt", ThreadedWhisperSTTService.Settings(language="fr"))
        self.llm = SettingsService(
            "llm", BoundedOllamaLLMService.Settings(system_instruction="old")
        )
        self.tts = SettingsService(
            "tts", KokoroTTSService.Settings(voice="ff_siwis", language="fr-fr")
        )
        self.user = SimpleNamespace(_user_turn_controller=SimpleNamespace(_user_turn=False))
        self.context = LLMContext()
        self.output = ForwardOnly()
        self.bridge = SimpleNamespace(language="fr")
        self.controller = RuntimeLanguageController(
            config=self.config,
            gate=self.gate,
            stt=self.stt,
            llm=self.llm,
            tts=self.tts,
            context=self.context,
            user_aggregator=self.user,
            output=self.output,
        )
        self.pipeline = Pipeline([self.gate, self.stt, self.llm, self.tts, self.output])
        self.worker = PipelineWorker(
            self.pipeline,
            params=PipelineParams(),
            observers=[self.controller],
            idle_timeout_secs=None,
        )
        self.responses = []

        async def reply(message, result):
            self.responses.append((message.msg_id, result))

        self.worker.rtvi.send_server_response = AsyncMock(side_effect=reply)
        self.controller.attach(self.worker, self.bridge)

        @self.worker.event_handler("on_pipeline_started")
        async def started(worker, frame):
            self.controller.ready.set()

        self.runner = WorkerRunner(handle_sigint=False, handle_sigterm=False)
        await self.runner.add_workers(self.worker)
        self.running = asyncio.create_task(self.runner.run())
        await asyncio.wait_for(self.controller.ready.wait(), 3)

    async def asyncTearDown(self):
        await self.controller.close()
        await self.runner.cancel()
        await asyncio.wait_for(self.running, 3)

    async def send(self, message):
        await self.controller.handle_client_message(self.worker.rtvi, message)

    async def response(self, message):
        async with asyncio.timeout(3):
            while True:
                matches = [result for msg_id, result in self.responses if msg_id == message.msg_id]
                if matches:
                    return matches[-1]
                await asyncio.sleep(0.01)

    async def test_all_services_and_tool_state_are_updated_before_success(self):
        message = request()
        await self.send(message)
        result = await self.response(message)
        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], "applied")
        self.assertEqual(result["previous_language"], "fr")
        self.assertEqual(self.stt.settings.language, "en")
        self.assertEqual(self.tts.settings.voice, "af_heart")
        self.assertIn("English (en)", str(self.llm.settings.system_instruction))
        self.assertEqual(self.bridge.language, "en")
        self.assertEqual(self.llm.response_language, "en")
        self.assertEqual(self.config["session_language"].code, "en")
        self.assertFalse(self.gate.blocked)
        tools = self.context.tools
        assert isinstance(tools, ToolsSchema)
        self.assertIn("Launch", tools.standard_tools[0].description)

    async def test_round_trip_preserves_history_and_uses_same_service_instances(self):
        self.context.add_message({"role": "user", "content": "Remember this turn"})
        for code in ("en", "fr", "en"):
            message = request(code)
            await self.send(message)
            self.assertTrue((await self.response(message))["ok"])
            self.assertEqual(self.controller.current.code, code)
        self.assertEqual(len(self.stt.applied), 3)
        self.assertEqual(len(self.tts.applied), 3)
        self.assertEqual(
            self.context.get_messages()[0], {"role": "user", "content": "Remember this turn"}
        )

    async def test_recognition_generation_and_playback_each_defer_changes(self):
        for target, field in (
            (self.stt, "has_pending_work"),
            (self.llm, "has_pending_work"),
            (self.user._user_turn_controller, "_user_turn"),
            (self.controller, "playing"),
        ):
            with self.subTest(field=field):
                setattr(target, field, True)
                code = "en" if self.controller.current.code == "fr" else "fr"
                message = request(code)
                await self.send(message)
                await asyncio.sleep(0.04)
                self.assertFalse(any(key == message.msg_id for key, _ in self.responses))
                self.assertTrue(self.gate.blocked)
                self.assertNotEqual(self.controller.current.code, code)
                setattr(target, field, False)
                self.assertTrue((await self.response(message))["ok"])

    async def test_playback_frames_release_a_pending_request_only_after_stop(self):
        await self.output.push_frame(BotStartedSpeakingFrame(), DOWN)
        message = request()
        await self.send(message)
        await asyncio.sleep(0.04)
        self.assertEqual(self.tts.settings.voice, "ff_siwis")
        await self.output.push_frame(BotStoppedSpeakingFrame(), DOWN)
        self.assertTrue((await self.response(message))["ok"])

    async def test_new_utterance_finishes_before_recognition_settings_change(self):
        await self.gate.process_frame(VADUserStartedSpeakingFrame(start_secs=0.2), DOWN)
        message = request()
        await self.send(message)
        await asyncio.sleep(0.03)
        self.assertEqual(self.stt.settings.language, "fr")
        await self.gate.process_frame(VADUserStoppedSpeakingFrame(stop_secs=0.2), DOWN)
        self.assertTrue((await self.response(message))["ok"])

    async def test_invalid_payloads_and_unknown_voice_leave_language_unchanged(self):
        for data in ([], {}, {"language": None}, {"language": "EN"}, {"language": True}):
            message = request(data=data)
            await self.send(message)
            self.assertEqual((await self.response(message))["code"], "invalid-language")
        self.tts._kokoro.voices.pop("af_heart")
        message = request()
        await self.send(message)
        self.assertEqual((await self.response(message))["code"], "unsupported-voice")
        self.assertFalse(self.gate.blocked)
        self.assertEqual(self.controller.current.code, "fr")

    async def test_same_language_is_a_no_op_and_retries_are_idempotent(self):
        message = request("fr")
        await self.send(message)
        self.assertFalse((await self.response(message))["changed"])
        await self.send(message)
        self.assertEqual(len(self.responses), 2)
        self.assertEqual(self.tts.applied, [])
        conflict = request("en", request_id=message.msg_id)
        await self.send(conflict)
        self.assertEqual(self.responses[-1][1]["code"], "request-id-conflict")

    async def test_pending_duplicates_busy_requests_and_state_queries(self):
        self.llm.has_pending_work = True
        message = request()
        await self.send(message)
        await self.send(message)
        self.assertEqual(self.responses, [])
        another = request("fr")
        await self.send(another)
        self.assertEqual((await self.response(another))["code"], "language-change-in-progress")
        query = request(kind="get-language")
        await self.send(query)
        state = await self.response(query)
        self.assertEqual((state["language"], state["pending_language"]), ("fr", "en"))
        self.llm.has_pending_work = False
        self.assertTrue((await self.response(message))["ok"])
        self.assertEqual(sum(key == message.msg_id for key, _ in self.responses), 1)

    async def test_a_second_request_cannot_release_the_gate_during_acknowledgement(self):
        first = request()
        sending_ack, release_ack = asyncio.Event(), asyncio.Event()

        async def reply(message, result):
            if message.msg_id == first.msg_id:
                sending_ack.set()
                await release_ack.wait()
            self.responses.append((message.msg_id, result))

        self.worker.rtvi.send_server_response = AsyncMock(side_effect=reply)
        await self.send(first)
        await asyncio.wait_for(sending_ack.wait(), 3)
        try:
            second = request("fr")
            await self.send(second)
            self.assertEqual((await self.response(second))["code"], "language-change-in-progress")
            self.assertTrue(self.gate.blocked)
        finally:
            release_ack.set()
        self.assertTrue((await self.response(first))["ok"])
        self.assertFalse(self.gate.blocked)

    async def test_timeout_before_updates_keeps_original_profile_and_resumes_input(self):
        self.config["runtime"]["language_change_timeout_secs"] = 0.04
        self.stt.has_pending_work = True
        message = request()
        await self.send(message)
        result = await self.response(message)
        self.assertFalse(result["ok"])
        self.assertFalse(result["reconnect_required"])
        self.assertEqual(self.tts.applied, [])
        self.assertEqual(self.controller.current.code, "fr")
        self.assertFalse(self.gate.blocked)

    async def test_unconfirmed_partial_update_ends_session_and_keeps_gate_closed(self):
        self.tts.ignore_update = True
        message = request()
        await self.send(message)
        result = await self.response(message)
        self.assertFalse(result["ok"])
        self.assertTrue(result["reconnect_required"])
        self.assertTrue(self.gate.blocked)
        await asyncio.wait_for(self.running, 3)

    async def test_failed_drain_does_not_apply_any_settings(self):
        message = request()
        with patch.object(self.worker, "flush_pipeline", AsyncMock(return_value=False)):
            await self.send(message)
            result = await self.response(message)
        self.assertFalse(result["ok"])
        self.assertFalse(result["reconnect_required"])
        self.assertEqual(self.stt.applied, [])

    async def test_cleanup_cancels_pending_work_without_late_acknowledgement(self):
        self.stt.has_pending_work = True
        await self.send(request())
        await self.controller.close()
        self.stt.has_pending_work = False
        await asyncio.sleep(0.03)
        self.assertEqual(self.responses, [])

    async def test_retry_cache_is_bounded(self):
        for _ in range(40):
            await self.send(request("fr"))
        self.assertEqual(len(self.controller._completed), 32)

    async def test_voice_tool_settles_before_real_pipeline_switch_and_preserves_new_game(self):
        from pixelpilot.language_requests import LanguageRequests
        from pixelpilot.player_context import (
            CAPABILITIES,
            LANGUAGE_CAPABILITY,
            PlayerContext,
            PlayerContextController,
        )
        from pixelpilot.session_prompt import SessionPromptState

        state = SessionPromptState(self.config["ollama"]["system_instruction"], "fr")
        self.controller.prompt_state = state
        context_controller = PlayerContextController(state, language_enabled=True)
        context_controller.apply(
            CAPABILITIES, "caps", {"version": 1, "supported": [LANGUAGE_CAPABILITY]}
        )
        runtime_request = request("en", request_id="voice-runtime")

        async def accept(*args, **kwargs):
            await self.send(runtime_request)
            return {
                "ok": True,
                "status": "setting-accepted",
                "language": "en",
                "settings_revision": 2,
            }

        requests = LanguageRequests(
            context_controller=context_controller,
            runtime=self.controller,
            bridge=SimpleNamespace(send_command=AsyncMock(side_effect=accept)),
            timeout=3,
        )
        self.addAsyncCleanup(requests.close)
        self.llm.has_pending_work = True
        _, spoken, operation = await asyncio.wait_for(requests.request("en"), 0.5)
        assert operation is not None
        self.assertIsNone(spoken)
        self.assertFalse(any(msg_id == runtime_request.msg_id for msg_id, _ in self.responses))
        state.set_context(PlayerContext(location="in_game", game_id="sea_wolf_hunt"))
        requests.settle(operation)
        self.llm.has_pending_work = False
        self.assertTrue((await self.response(runtime_request))["ok"])
        self.assertEqual(state.snapshot.language, "en")
        self.assertEqual(state.context.game_id, "sea_wolf_hunt")
        self.llm.push_frame = AsyncMock(wraps=self.llm.push_frame)
        await requests.handle_message(
            self.worker.rtvi,
            SimpleNamespace(
                msg_id="voice-final",
                type="voice-language-result",
                data={
                    "command_id": operation.command_id,
                    "context_epoch": context_controller.epoch,
                    "settings_revision": 2,
                    "language": "en",
                    "status": "applied",
                    "runtime_request_id": runtime_request.msg_id,
                },
            ),
        )
        assert requests._task is not None
        await asyncio.wait_for(requests._task, 1)
        self.llm.push_frame.assert_awaited_once()
