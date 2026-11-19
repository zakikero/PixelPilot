"""Exercise native-work ownership and real SDK behavior with local HTTP fakes."""

import asyncio
import json
import threading
import time
import unittest
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import httpx
from openai import AsyncOpenAI, BadRequestError
from pipecat.adapters.schemas.tools_schema import ToolsSchema
from pipecat.frames.frames import InputAudioRawFrame, LLMTextFrame, VADUserStoppedSpeakingFrame
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.frame_processor import FrameDirection
from pipecat.services.ollama.llm import OLLamaLLMService
from pipecat.utils.types import NOT_GIVEN

from pixelpilot.arcade_tools import arcade_tools
from pixelpilot.player_context import PlayerContext
from pixelpilot.prompts import system_instruction, turn_language_instruction
from pixelpilot.services import BoundedOllamaLLMService, ThreadedWhisperSTTService, check_ollama
from pixelpilot.session_prompt import SessionPromptState
from pixelpilot.settings import load_config


class WhisperTests(unittest.IsolatedAsyncioTestCase):
    stt: Any  # Fault-injected model and metric methods intentionally replace upstream types.

    async def asyncSetUp(self):
        with patch.object(ThreadedWhisperSTTService, "_load"):
            self.stt = ThreadedWhisperSTTService(
                settings=ThreadedWhisperSTTService.Settings(model="fake", language=None),
                max_segment_secs=30.0,
                max_pending_segments=2,
            )
        self.stt.start_processing_metrics = AsyncMock()
        self.stt.stop_processing_metrics = AsyncMock()
        self.stt._handle_transcription = AsyncMock()
        self.addAsyncCleanup(self.stt.cleanup)

    async def test_lazy_inference_does_not_block_the_event_loop(self):
        thread_ids = []
        main_thread = threading.get_ident()

        def transcribe(*args, **kwargs):
            thread_ids.append(threading.get_ident())

            def segments():
                thread_ids.append(threading.get_ident())
                time.sleep(0.1)
                yield SimpleNamespace(text="hello", no_speech_prob=0.1)
                yield SimpleNamespace(text="noise", no_speech_prob=0.9)

            return segments(), None

        self.stt._model = SimpleNamespace(transcribe=transcribe)

        async def collect():
            return [frame async for frame in self.stt.run_stt(bytes(1600))]

        pending = asyncio.create_task(collect())
        ticks = 0
        while not pending.done():
            await asyncio.sleep(0.005)
            ticks += 1
            if not pending.done():
                self.assertTrue(self.stt.has_pending_work)
        frames = await pending
        self.assertGreater(ticks, 3)
        self.assertTrue(all(identity != main_thread for identity in thread_ids))
        self.assertEqual(len(set(thread_ids)), 1)
        self.assertEqual([frame.text for frame in frames], ["hello "])
        self.stt.stop_processing_metrics.assert_awaited_once()
        self.assertFalse(self.stt.has_pending_work)

    async def test_inference_failure_closes_its_metrics(self):
        self.stt._model = SimpleNamespace(
            transcribe=lambda *a, **k: (_ for _ in ()).throw(RuntimeError("inference failed"))
        )
        with self.assertRaisesRegex(RuntimeError, "inference failed"):
            _ = [frame async for frame in self.stt.run_stt(bytes(1600))]
        self.stt.stop_processing_metrics.assert_awaited_once()
        self.assertFalse(self.stt.has_pending_work)

    async def test_queued_question_is_not_separated_from_its_wake_phrase(self):
        texts = iter(["Hey Sea Wolf,", "tell me a game tip."])
        self.stt._model = SimpleNamespace(
            transcribe=lambda *args, **kwargs: (
                iter([SimpleNamespace(text=next(texts), no_speech_prob=0.1)]),
                None,
            )
        )
        self.stt._segment_queue.put_nowait(b"queued question")
        first = [frame async for frame in self.stt.run_stt(bytes(1600))]
        self.assertEqual(first, [])
        self.stt._segment_queue.get_nowait()
        second = [frame async for frame in self.stt.run_stt(bytes(1600))]
        self.assertEqual([frame.text for frame in second], ["Hey Sea Wolf, tell me a game tip. "])

    async def test_wake_transcript_waits_for_question_still_being_spoken(self):
        texts = iter(["Hey Sea Wolf,", "tell me a game tip."])
        self.stt._model = SimpleNamespace(
            transcribe=lambda *args, **kwargs: (
                iter([SimpleNamespace(text=next(texts), no_speech_prob=0.1)]),
                None,
            )
        )
        self.stt._user_speaking = True
        self.assertEqual([frame async for frame in self.stt.run_stt(bytes(1600))], [])
        self.stt._user_speaking = False
        frames = [frame async for frame in self.stt.run_stt(bytes(1600))]
        self.assertEqual([frame.text for frame in frames], ["Hey Sea Wolf, tell me a game tip. "])

    async def test_coalescing_does_not_wait_forever_under_steady_input(self):
        self.stt._model = SimpleNamespace(
            transcribe=lambda *args, **kwargs: (
                iter([SimpleNamespace(text="speech", no_speech_prob=0.1)]),
                None,
            )
        )
        self.stt._segment_queue.put_nowait(b"always another segment")
        frames = []
        for _ in range(3):
            frames.extend([frame async for frame in self.stt.run_stt(bytes(1600))])
        self.assertEqual([frame.text for frame in frames], ["speech speech speech "])

    async def test_graceful_stop_sentinel_does_not_hide_the_last_transcript(self):
        self.stt._model = SimpleNamespace(
            transcribe=lambda *args, **kwargs: (
                iter([SimpleNamespace(text="last words", no_speech_prob=0.1)]),
                None,
            )
        )
        self.stt._segment_queue.put_nowait(None)
        frames = [frame async for frame in self.stt.run_stt(bytes(1600))]
        self.assertEqual([frame.text for frame in frames], ["last words "])

    async def test_cancelled_inference_is_joined_before_cleanup_finishes(self):
        entered, release = threading.Event(), threading.Event()

        def transcribe(*args, **kwargs):
            entered.set()
            release.wait(timeout=5)
            return iter([]), None

        self.stt._model = SimpleNamespace(transcribe=transcribe)
        pending = asyncio.create_task(anext(self.stt.run_stt(bytes(1600))))
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait, 2))
            pending.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await pending
            cleanup = asyncio.create_task(self.stt.cleanup())
            await asyncio.sleep(0.02)
            self.assertFalse(cleanup.done())
        finally:
            release.set()
        await asyncio.wait_for(cleanup, timeout=2)

    async def test_overload_is_explicit_and_does_not_grow_the_queue(self):
        self.stt._segment_queue.put_nowait(b"first")
        self.stt._segment_queue.put_nowait(b"second")
        self.stt.push_error = AsyncMock()
        await self.stt._handle_user_stopped_speaking(VADUserStoppedSpeakingFrame())
        self.assertEqual(self.stt._segment_queue.qsize(), 2)
        error = self.stt.push_error.await_args
        assert error is not None
        self.assertTrue(error.kwargs["force_treat_as_permanent"])

    async def test_continuous_speech_cannot_grow_the_audio_buffer_forever(self):
        self.stt._sample_rate = 16000
        self.stt._user_speaking = True
        self.stt.push_error = AsyncMock()
        frame = InputAudioRawFrame(bytes(31 * 32000), 16000, 1)
        await self.stt.process_audio_frame(frame, FrameDirection.DOWNSTREAM)
        self.assertEqual(len(self.stt._audio_buffer), 0)
        self.stt.push_error.assert_awaited_once()


def sse(content="hello"):
    chunk = {
        "id": "test",
        "object": "chat.completion.chunk",
        "created": 1,
        "model": "fake",
        "choices": [{"index": 0, "delta": {"content": content}, "finish_reason": None}],
    }
    return f"data: {json.dumps(chunk)}\n\n".encode()


class OllamaTests(unittest.IsolatedAsyncioTestCase):
    llm: Any  # Tests replace the stream and frame sink without starting a pipeline.

    async def asyncSetUp(self):
        config = load_config()
        self.limits = dict(config["ollama"])
        self.llm = BoundedOllamaLLMService(
            limits=self.limits,
            history=config["history"],
            settings=BoundedOllamaLLMService.Settings(model="fake", max_tokens=160),
        )
        self.llm.push_frame = AsyncMock()
        self.addAsyncCleanup(self.llm.cleanup)

    async def use_transport(self, handler):
        await self.llm._client.close()
        self.llm._client = AsyncOpenAI(
            api_key="ollama",
            base_url="http://ollama.invalid/v1",
            max_retries=1,
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )

    async def test_capability_change_during_plain_reply_does_not_restore_stale_tools(self):
        supported = False
        self.llm.tools_provider = lambda: arcade_tools("en", language_requests=supported)
        self.llm._tool_gate = lambda context: False
        context = LLMContext([{"role": "user", "content": "Hello"}], tools=arcade_tools("en"))

        async def generate(llm, current):
            nonlocal supported
            self.assertIs(current.tools, NOT_GIVEN)
            supported = True

        with patch.object(OLLamaLLMService, "_process_context", generate):
            await self.llm._process_context(context)
        tools = context.tools
        assert isinstance(tools, ToolsSchema)
        self.assertIn("changer_langue", [tool.name for tool in tools.standard_tools])

    async def test_game_switch_changes_only_the_latest_outgoing_user_message(self):
        requests = []

        def handler(request):
            requests.append(json.loads(request.content))
            return httpx.Response(200, content=sse() + b"data: [DONE]\n\n")

        await self.use_transport(handler)
        state = SessionPromptState(load_config()["ollama"]["system_instruction"], "fr")
        self.llm.prompt_state = state
        self.llm.settings.apply_update(
            self.llm.Settings(system_instruction=system_instruction(state.knowledge, "fr"))
        )
        context = LLMContext(
            [
                {"role": "system", "content": "Separate context instruction"},
                {"role": "user", "content": "Comment joue-t-on à Sea Wolf Classic ?"},
                {"role": "assistant", "content": "Dans Classic, tourne la tête pour viser."},
                {"role": "user", "content": "Tu as un conseil ?"},
            ]
        )
        original = json.loads(json.dumps(context.get_messages()))
        for player, location_text in (
            (PlayerContext(), "unknown"),
            (PlayerContext(location="launcher", launcher_view="game_selection"), "game_selection"),
            (PlayerContext(location="transitioning", target_game_id="sea_wolf_hunt"), "pending"),
            (PlayerContext(location="in_game", game_id="sea_wolf_hunt"), "sea_wolf_hunt"),
            (PlayerContext(location="in_game", game_id="sea_wolf_escape"), "sea_wolf_escape"),
        ):
            state.set_context(player)
            stream = await self.llm.get_chat_completions(context)
            await stream.close()
            messages = requests[-1]["messages"]
            self.assertEqual(messages[:-1], requests[0]["messages"][:-1])
            self.assertEqual(messages[0]["content"], system_instruction(state.knowledge, "fr"))
            self.assertIn("« Où suis-je ? » ou « C'est quel jeu ? »", messages[0]["content"])
            self.assertIn("« Tu as un conseil ? » concernent ce jeu.", messages[0]["content"])
            self.assertEqual(messages[1:-1], original[:-1])
            note = state.snapshot.player_context_note()
            self.assertIn(location_text, note)
            self.assertEqual(
                messages[-1]["content"],
                f"{original[-1]['content']}\n\n{turn_language_instruction('fr')}\n\n{note}",
            )
            self.assertEqual(sum(str(m).count("CURRENT PLAYER CONTEXT") for m in messages), 1)
            self.assertEqual(context.get_messages(), original)

    async def test_each_language_switch_refreshes_the_actual_request_without_changing_history(self):
        requests = []

        def handler(request):
            requests.append(json.loads(request.content))
            return httpx.Response(200, content=sse() + b"data: [DONE]\n\n")

        await self.use_transport(handler)
        context = LLMContext(
            [
                {"role": "user", "content": "Comment je joue à Sea Wolf Hunt ?"},
                {
                    "role": "assistant",
                    "content": "Vise avec les manettes et tire avec les gâchettes.",
                },
                {"role": "user", "content": "Et les torpilles ?"},
            ]
        )
        original = json.loads(json.dumps(context.get_messages()))
        knowledge = load_config()["ollama"]["system_instruction"]
        state = SessionPromptState(knowledge, "fr")
        state.set_context(PlayerContext(location="in_game", game_id="sea_wolf_hunt"))
        self.llm.prompt_state = state
        for language in ("fr", "en", "fr", "en"):
            state.set_language(language)
            self.llm.settings.apply_update(
                self.llm.Settings(system_instruction=system_instruction(knowledge, language))
            )
            self.llm.response_language = language
            stream = await self.llm.get_chat_completions(context)
            await stream.close()
            messages = requests[-1]["messages"]
            self.assertEqual(messages[0]["content"], system_instruction(knowledge, language))
            self.assertEqual(
                messages[-1]["content"],
                f"{original[-1]['content']}\n\n{turn_language_instruction(language)}"
                f"\n\n{state.snapshot.player_context_note()}",
            )
            self.assertEqual(
                sum("[Application instruction:" in str(message["content"]) for message in messages),
                1,
            )
            self.assertEqual(context.get_messages(), original)
        self.assertEqual(len(requests), 4)

    async def test_language_reminder_preserves_tool_exchange_and_results(self):
        context = LLMContext(
            [
                {"role": "user", "content": "Lance Sea Wolf Hunt."},
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "command-1",
                            "type": "function",
                            "function": {
                                "name": "lancer_jeu",
                                "arguments": '{"jeu":"sea_wolf_hunt"}',
                            },
                        }
                    ],
                },
                {"role": "tool", "tool_call_id": "command-1", "content": "Le jeu est lancé."},
            ]
        )
        original = json.loads(json.dumps(context.get_messages()))
        params = self.llm.get_llm_adapter().get_llm_invocation_params(
            context, system_instruction=None, convert_developer_to_user=True
        )
        state = SessionPromptState("Game facts", "fr")
        self.llm.prompt_state = state
        request = self.llm.build_chat_completion_params(params)
        self.assertEqual(
            request["messages"][1]["content"],
            f"{original[0]['content']}\n\n{turn_language_instruction('fr')}"
            f"\n\n{state.snapshot.player_context_note()}",
        )
        self.assertEqual(request["messages"][2:], original[1:])
        self.assertEqual(context.get_messages(), original)

    async def test_language_reminder_preserves_multimodal_content(self):
        content = [
            {"type": "text", "text": "How do I play this game?"},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64,fixture"}},
        ]
        request = self.llm.build_chat_completion_params(
            {"messages": [{"role": "user", "content": content}]}
        )
        self.assertEqual(request["messages"][0]["content"][:-1], content)
        self.assertEqual(
            request["messages"][0]["content"][-1],
            {"type": "text", "text": turn_language_instruction("fr")},
        )
        self.assertEqual(len(content), 2)

    async def test_language_reminder_covers_a_greeting_without_a_user_turn(self):
        context = LLMContext()
        params = self.llm.get_llm_adapter().get_llm_invocation_params(
            context, system_instruction=None, convert_developer_to_user=True
        )
        request = self.llm.build_chat_completion_params(params)
        self.assertEqual(
            request["messages"],
            [{"role": "user", "content": turn_language_instruction("fr")}],
        )
        self.assertEqual(context.get_messages(), [])

    async def test_client_has_bounded_timeouts_and_one_retry(self):
        self.assertEqual(self.llm._client.max_retries, 1)
        self.assertEqual(self.llm._client.timeout.connect, 3.0)
        self.assertEqual(self.llm._client.timeout.read, 15.0)

    async def test_transient_request_failure_retries_once(self):
        requests = []

        def handler(request):
            requests.append(request)
            if len(requests) == 1:
                return httpx.Response(503, json={"error": {"message": "busy"}})
            return httpx.Response(200, content=sse() + b"data: [DONE]\n\n")

        await self.use_transport(handler)
        stream = await self.llm.get_chat_completions(LLMContext())
        try:
            chunks = [chunk async for chunk in stream]
        finally:
            await stream.close()
        self.assertEqual(len(requests), 2)
        self.assertEqual(chunks[0].choices[0].delta.content, "hello")
        params = json.loads(requests[-1].content)
        self.assertEqual(params["max_tokens"], 160)

    async def test_permanent_request_error_is_not_retried(self):
        requests = []

        def handler(request):
            requests.append(request)
            return httpx.Response(400, json={"error": {"message": "bad model"}})

        await self.use_transport(handler)
        with self.assertRaises(BadRequestError):
            await self.llm.get_chat_completions(LLMContext())
        self.assertEqual(len(requests), 1)

    async def test_stalled_stream_has_total_deadline_and_is_closed(self):
        class StalledStream(httpx.AsyncByteStream):
            closed = False

            async def __aiter__(self):
                yield sse()
                await asyncio.sleep(10)

            async def aclose(self):
                self.closed = True

        body = StalledStream()
        await self.use_transport(lambda request: httpx.Response(200, stream=body))
        # Prime SDK header/platform initialization outside the deliberately tiny
        # stream deadline; production uses the configured 60-second budget.
        warmup = await self.llm.get_chat_completions(LLMContext())
        await warmup.close()
        self.limits["turn_timeout_secs"] = 0.08
        with self.assertRaises(TimeoutError):
            await self.llm._process_context(LLMContext())
        self.assertTrue(body.closed)

    async def test_partial_stream_is_never_replayed(self):
        requests = []

        class BrokenStream(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield sse()
                raise httpx.ReadError("stream lost")

        def handler(request):
            requests.append(request)
            return httpx.Response(200, stream=BrokenStream())

        await self.use_transport(handler)
        with self.assertRaises(httpx.ReadError):
            await self.llm._process_context(LLMContext())
        self.assertEqual(len(requests), 1)
        output = [call.args[0] for call in self.llm.push_frame.await_args_list]
        self.assertEqual(
            [frame.text for frame in output if isinstance(frame, LLMTextFrame)], ["hello"]
        )

    async def test_cleanup_closes_the_http_client(self):
        await self.llm.cleanup()
        self.assertTrue(self.llm._client.is_closed())


class PreflightTests(unittest.IsolatedAsyncioTestCase):
    async def test_missing_model_is_actionable_without_an_inference_request(self):
        config = load_config()["ollama"]
        requests = []

        def handler(request):
            requests.append(request)
            return httpx.Response(200, json={"data": []})

        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        with patch("pixelpilot.services.httpx.AsyncClient", return_value=client):
            with self.assertRaisesRegex(RuntimeError, "ollama pull"):
                await check_ollama(config)
        self.assertEqual([request.method for request in requests], ["GET"])
