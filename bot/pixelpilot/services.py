# Copyright (c) 2024-2026, Daily
# SPDX-License-Identifier: BSD 2-Clause License

"""Small compatibility adapters for the pinned Pipecat 1.12.0 services.

Whisper's lazy segment iterator must run with transcribe() off the event loop.
Ollama needs explicit client limits and a deadline over the entire streamed turn.
Recheck these overrides before changing the Pipecat pin.
"""

import asyncio
import time
from collections.abc import AsyncGenerator, Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any, cast

import httpx
import numpy as np
from loguru import logger
from openai import AsyncOpenAI
from pipecat.frames.frames import (
    Frame,
    FunctionCallsStartedFrame,
    InputAudioRawFrame,
    LLMTextFrame,
    TranscriptionFrame,
    TTSSpeakFrame,
)
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.frame_processor import FrameDirection
from pipecat.services.ollama.llm import OLLamaLLMService
from pipecat.services.whisper.stt import WhisperSTTService
from pipecat.transcriptions.language import Language
from pipecat.utils.time import time_now_iso8601
from pipecat.utils.types import NOT_GIVEN, assert_given

from .history import trim_history
from .localization import LanguageCode
from .prompts import system_instruction, turn_language_instruction
from .session_prompt import SessionPromptState


class ThreadedWhisperSTTService(WhisperSTTService):
    """Serialize inference, including lazy decoding, on one dedicated thread."""

    def __init__(self, *, max_segment_secs: float, max_pending_segments: int, **kwargs):
        super().__init__(**kwargs)
        self._max_segment_secs = max_segment_secs
        self._segment_queue = asyncio.Queue(maxsize=max_pending_segments)
        self._inference_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="whisper")
        self._pending_text: list[str] = []
        self._coalesced_segments = 0
        self._max_coalesced_segments = max_pending_segments + 1
        self._active_inferences = 0

    @property
    def has_pending_work(self) -> bool:
        return bool(
            self._active_inferences
            or self._user_speaking
            or not self._segment_queue.empty()
            or self._pending_text
        )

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
        self._active_inferences += 1
        try:
            async for frame in self._run_stt(audio):
                yield frame
        finally:
            self._active_inferences -= 1

    async def _run_stt(self, audio: bytes) -> AsyncGenerator[Frame, None]:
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

    def __init__(
        self,
        *,
        limits: dict[str, Any],
        history: dict[str, Any],
        tool_gate: Callable[[LLMContext], bool] | None = None,
        response_language: LanguageCode = "fr",
        action_rescue: Callable[[Any, LLMContext], Awaitable[bool]] | None = None,
        action_fallback: str | Callable[[], str] | None = None,
        claims_action: Callable[[str], bool] | None = None,
        prompt_state: SessionPromptState | None = None,
        **kwargs,
    ):
        self._limits = limits
        self._history_limits = {k: v for k, v in history.items() if k != "idle_reset_secs"}
        self._idle_reset_secs = history.get("idle_reset_secs")
        self._last_turn_at: float | None = None
        # Small local models call any advertised tool, even for plain questions.
        # The gate decides per generation whether the context's tools are offered.
        self._tool_gate = tool_gate
        self.tools_provider: Callable[[], Any] | None = None
        self.response_language: LanguageCode = response_language
        self.prompt_state = prompt_state
        self._active_generations = 0
        # During an action turn the model's text is held back until it is known
        # whether it called a tool. With a tool, only the tool's confirmation is
        # spoken. Without one, the rescue may still act on a clear request
        # (True = handled); otherwise the held reply is spoken, unless it claims
        # an action that never happened, which becomes the fallback sentence.
        self._action_rescue = action_rescue
        self._claims_action = claims_action
        self._held_text: list[LLMTextFrame] = []
        # Small models sometimes write a tool call as JSON text. Nothing from the
        # first "{" of a response on is ever spoken.
        self._wrote_json = False
        self._action_fallback = action_fallback
        self._action_turn = False
        self._tool_called = False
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

    @property
    def has_pending_work(self) -> bool:
        queued = getattr(self, "_sequential_runner_queue", None)
        return bool(
            self._active_generations
            or self._function_call_tasks
            or (queued is not None and not queued.empty())
        )

    def build_chat_completion_params(self, params_from_context) -> dict:
        params = super().build_chat_completion_params(params_from_context)
        messages = [dict(message) for message in params["messages"]]
        snapshot = self.prompt_state.snapshot if self.prompt_state is not None else None
        language = snapshot.language if snapshot is not None else self.response_language
        instruction = turn_language_instruction(language)
        if snapshot is not None and self.prompt_state is not None:
            logger.debug("LLM context revision={} language={} location={} game={}",
                         snapshot.revision, snapshot.language, snapshot.context.location,
                         snapshot.context.game_id)
            # A scene change should first affect the outbound user turn, after the history.
            instruction = f"{instruction}\n\n{snapshot.player_context_note()}"
            managed = {
                "role": "system",
                "content": system_instruction(self.prompt_state.knowledge, language),
            }
            # The pinned adapter prepends the service instruction before this method.
            # Keep separate context-originated system messages and all tool exchanges.
            if messages and messages[0].get("role") == "system" and (
                messages[0].get("content") == getattr(self.settings, "system_instruction", None)
            ):
                messages[0] = managed
            else:
                messages.insert(0, managed)
        for message in reversed(messages):
            if message.get("role") != "user":
                continue
            content = message.get("content")
            if isinstance(content, str):
                message["content"] = f"{content}\n\n{instruction}"
            else:
                message["content"] = [*(content or []), {"type": "text", "text": instruction}]
            break
        else:
            messages.append({"role": "user", "content": instruction})
        # Ollama's Llama template supports user/assistant/tool turns. Reinforce the
        # current setting beside the latest question, including after tool calls.
        # Keep the recorded transcript and conversation history free of reminders.
        params["messages"] = messages
        return params

    async def _process_context(self, context: LLMContext):
        self._active_generations += 1
        try:
            await self._generate_context(context)
        finally:
            self._active_generations -= 1

    def _fallback_text(self) -> str:
        fallback = self._action_fallback
        return fallback() if callable(fallback) else fallback or ""

    def _idle(self) -> bool:
        """True when the previous player turn is older than the idle reset delay."""
        now = time.monotonic()
        last, self._last_turn_at = self._last_turn_at, now
        return (
            self._idle_reset_secs is not None
            and last is not None
            and now - last > self._idle_reset_secs
        )

    async def _generate_context(self, context: LLMContext):
        idle = self._idle()
        removed = trim_history(context, **self._history_limits, forget_all=idle)
        if idle and removed:
            logger.info("Conversation idle; forgot {} old messages", removed)
        elif removed:
            logger.debug("Discarded {} old context messages", removed)
        if self.tools_provider is not None:
            context.set_tools(self.tools_provider())
        tools = context.tools
        offered = tools is not NOT_GIVEN and (self._tool_gate is None or self._tool_gate(context))
        withhold = tools is not NOT_GIVEN and not offered
        if withhold:
            context.set_tools(NOT_GIVEN)
        self._action_turn = offered and self._action_fallback is not None
        self._tool_called = False
        self._held_text = []
        self._wrote_json = False
        self._spoke = False
        try:
            async with asyncio.timeout(self._limits["turn_timeout_secs"]):
                await super()._process_context(context)
        finally:
            if withhold:
                context.set_tools(self.tools_provider() if self.tools_provider is not None else tools)
            action_turn, self._action_turn = self._action_turn, False
            held, self._held_text = self._held_text, []
        if not action_turn and not self._tool_called and self._wrote_json and not self._spoke:
            # Only JSON, nothing spoken: act on a clear request, else say so.
            if self._action_rescue is not None and await self._action_rescue(self, context):
                return
            if self._action_fallback is not None:
                await self.push_frame(TTSSpeakFrame(self._fallback_text()))
            return
        if not action_turn or self._tool_called:
            if held:
                logger.debug("Dropped text around a tool call: {}", "".join(f.text for f in held))
            return
        if self._action_rescue is not None and await self._action_rescue(self, context):
            return
        reply = "".join(frame.text for frame in held)
        claimed = self._claims_action is not None and self._claims_action(reply)
        if not reply.strip() or self._wrote_json or claimed:
            logger.info("Reply claims an action without a tool call: {!r}", reply)
            await self.push_frame(TTSSpeakFrame(self._fallback_text()))
            return
        # An ordinary answer or conversation: speak it as usual.
        for frame in held:
            await self.push_frame(frame)

    async def push_frame(self, frame: Frame, direction: FrameDirection = FrameDirection.DOWNSTREAM):
        if isinstance(frame, LLMTextFrame) and direction == FrameDirection.DOWNSTREAM:
            if self._wrote_json:
                return
            if "{" in frame.text:
                self._wrote_json = True
                logger.warning("Model wrote JSON (a tool call as text?); it is not spoken")
                before = frame.text.split("{", 1)[0]
                if not before:
                    return
                frame = LLMTextFrame(before)
        if self._action_turn:
            if isinstance(frame, FunctionCallsStartedFrame):
                self._tool_called = True
            elif isinstance(frame, LLMTextFrame):
                # Held until the turn shows whether the model acted through a tool.
                self._held_text.append(frame)
                return
        if isinstance(frame, LLMTextFrame) and frame.text.strip():
            self._spoke = True
        await super().push_frame(frame, direction)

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


async def warm_ollama(config: dict[str, Any]) -> None:
    """Load the model into memory while the session starts, not on the first question.

    Loading takes several seconds after Ollama unloads an idle model. This uses
    the native API, since an empty /api/generate request only loads the model.
    Failures are logged: the first answer then just pays the loading time.
    """
    url = config["host"].removesuffix("/v1") + "/api/generate"
    timeout = httpx.Timeout(config["read_timeout_secs"], connect=config["connect_timeout_secs"])
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(url, json={"model": config["model"]})
            response.raise_for_status()
    except httpx.HTTPError as error:
        logger.warning("Ollama warm-up failed; the first answer may be slow: {}", error)
    else:
        logger.info("Ollama model {} loaded", config["model"])
