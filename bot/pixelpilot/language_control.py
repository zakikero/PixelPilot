"""Coordinated runtime language changes for the pinned Pipecat 1.12 pipeline."""

import asyncio
from collections import OrderedDict
from typing import Any

from loguru import logger
from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    Frame,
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
from pipecat.observers.base_observer import BaseObserver, FramePushed
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.services.kokoro.tts import KokoroTTSService
from pipecat.transcriptions.language import Language

from .arcade_tools import arcade_tools
from .localization import SessionLanguage, resolve_language, session_language
from .prompts import system_instruction
from .services import BoundedOllamaLLMService, ThreadedWhisperSTTService

SET_LANGUAGE = "set-language"
GET_LANGUAGE = "get-language"


class LanguageInputGate(FrameProcessor):
    """Finish an existing utterance, suppress new ones while reconfiguring.

    Place after VAD so it keeps observing silence and utterance boundaries.
    An utterance begun while blocked stays suppressed through its stop, even
    if the change is acknowledged before the speaker finishes it.
    """

    def __init__(self):
        super().__init__()
        self.blocked = False
        self.speaking = False
        self.suppressed_utterance = False

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if direction == FrameDirection.DOWNSTREAM:
            if self.blocked and isinstance(
                frame, (InputTextRawFrame, LLMMessagesAppendFrame, LLMRunFrame)
            ):
                return
            if isinstance(frame, VADUserStartedSpeakingFrame):
                if not self.speaking and (self.blocked or self.suppressed_utterance):
                    self.suppressed_utterance = True
                    return
                self.speaking = True
            elif isinstance(frame, VADUserStoppedSpeakingFrame):
                if self.suppressed_utterance:
                    self.suppressed_utterance = False
                    return
                self.speaking = False
            elif isinstance(frame, InputAudioRawFrame):
                if self.suppressed_utterance or (self.blocked and not self.speaking):
                    return
        await self.push_frame(frame, direction)


class RuntimeLanguageController(BaseObserver):
    """One pending request, bounded retries, and an acknowledgement after fences.

    The flush barrier drains queued frames, while busy checks also cover work
    running outside processor queues (Whisper, tool calls and audio playback).
    A failed update is fail-closed: an uncertain partially updated session ends
    rather than accepting new input with mismatched services.
    """

    def __init__(self, *, config, gate, stt, llm, tts, context, user_aggregator, output,
                 prompt_state=None):
        super().__init__()
        self.config = config
        self.gate = gate
        self.stt = stt
        self.llm = llm
        self.tts = tts
        self.context = context
        self.user_aggregator = user_aggregator
        self.output = output
        self.prompt_state = prompt_state
        self.result_listeners = []
        self.current: SessionLanguage = session_language(config)
        self.pending: SessionLanguage | None = None
        self.worker: Any = None
        self.rtvi: Any = None
        self.bridge: Any = None
        self.playing = False
        self.ready = asyncio.Event()
        self._closed = False
        self._request_task: asyncio.Task | None = None
        self._request_id: str | None = None
        self._completed: OrderedDict[str, tuple[str, dict[str, Any]]] = OrderedDict()

    def attach(self, worker, bridge=None):
        self.worker = worker
        self.rtvi = worker.rtvi
        self.bridge = bridge
        self.rtvi.add_event_handler("on_client_message", self.handle_client_message)

    def state(self) -> dict[str, Any]:
        return {
            "language": self.current.code,
            "tts_voice": self.current.tts_voice,
            "tts_language": self.current.tts_language,
            "pending_language": self.pending.code if self.pending else None,
        }

    async def on_push_frame(self, data: FramePushed):
        if data.source is self.output and data.direction == FrameDirection.DOWNSTREAM:
            if isinstance(data.frame, BotStartedSpeakingFrame):
                self.playing = True
            elif isinstance(data.frame, BotStoppedSpeakingFrame):
                self.playing = False

    def _busy(self) -> bool:
        # These two framework internals cover turn timers and synthesis before
        # playback starts. Recheck with the compatibility adapters on pin changes.
        turn = self.user_aggregator._user_turn_controller
        return bool(
            self.gate.speaking
            or self.stt.has_pending_work
            or turn._user_turn
            or self.llm.has_pending_work
            or self.tts._turn_context_id
            or self.tts._audio_contexts
            or self.playing
        )

    async def _reply(self, message, result):
        if not self._closed:
            if result.get("ok") is False:
                result = {"reconnect_required": False, **result}
            await self.rtvi.send_server_response(message, result)

    async def handle_client_message(self, rtvi, message):
        if self._closed:
            return
        if message.type == GET_LANGUAGE:
            await self._reply(
                message,
                {"ok": True, "status": "changing" if self.pending else "ready", **self.state()},
            )
            return
        if message.type != SET_LANGUAGE:
            return
        data = message.data
        if not isinstance(data, dict) or "language" not in data:
            await self._reply(
                message,
                {
                    "ok": False,
                    "code": "invalid-language",
                    "message": "Expected data.d.language to be 'en' or 'fr'.",
                    **self.state(),
                },
            )
            return
        try:
            selected = resolve_language(self.config, {"language": data["language"]})
        except ValueError as error:
            await self._reply(
                message,
                {
                    "ok": False,
                    "code": "invalid-language",
                    "message": str(error),
                    **self.state(),
                },
            )
            return
        if message.msg_id in self._completed:
            previous_code, result = self._completed[message.msg_id]
            if previous_code == selected.code:
                await self._reply(message, result)
            else:
                await self._reply(
                    message,
                    {
                        "ok": False,
                        "code": "request-id-conflict",
                        **self.state(),
                    },
                )
            return
        if self.pending is not None:
            if message.msg_id == self._request_id and selected.code == self.pending.code:
                return  # The original request will receive its final response.
            await self._reply(
                message,
                {
                    "ok": False,
                    "code": (
                        "request-id-conflict"
                        if message.msg_id == self._request_id
                        else "language-change-in-progress"
                    ),
                    **self.state(),
                },
            )
            return
        if selected.code == self.current.code:
            result = {"ok": True, "status": "applied", "changed": False, **self.state()}
            self._remember(message.msg_id, selected.code, result)
            await self._reply(message, result)
            return
        if selected.tts_voice not in self.tts._kokoro.voices:
            await self._reply(
                message,
                {
                    "ok": False,
                    "code": "unsupported-voice",
                    "message": "The selected voice is not present in the loaded Kokoro voices file.",
                    **self.state(),
                },
            )
            return
        self.pending = selected
        self._request_id = message.msg_id
        self.gate.blocked = True
        # Do not hold RTVI's message loop: tool results must still arrive while
        # the current turn finishes. Cleanup owns and cancels this task.
        self._request_task = asyncio.create_task(self._change(message, selected))

    def _remember(self, request_id, code, result):
        self._completed[request_id] = (code, result)
        for listener in self.result_listeners:
            listener(request_id, code, dict(result))
        while len(self._completed) > 32:
            self._completed.popitem(last=False)

    async def _wait_for_idle(self, timeout):
        while True:
            while self._busy():
                await asyncio.sleep(0.02)
            if not await self.worker.flush_pipeline(timeout=timeout):
                raise RuntimeError("The pipeline could not confirm it had drained")
            if not self._busy():
                return

    async def _change(self, message, selected):
        updates_sent = False
        previous = self.current
        timeout = self.config["runtime"]["language_change_timeout_secs"]
        try:
            async with asyncio.timeout(timeout):
                await self.ready.wait()
                await self._wait_for_idle(timeout)
                instruction = system_instruction(
                    self.config["ollama"]["system_instruction"], selected.code
                )
                if self.prompt_state is not None:
                    instruction = self.prompt_state.render(language=selected.code)
                updates_sent = True
                await self.worker.queue_frames(
                    [
                        STTUpdateSettingsFrame(
                            service=self.stt,
                            delta=ThreadedWhisperSTTService.Settings(
                                language=selected.code,
                                initial_prompt=selected.stt_initial_prompt,
                            ),
                        ),
                        LLMUpdateSettingsFrame(
                            service=self.llm,
                            delta=BoundedOllamaLLMService.Settings(system_instruction=instruction),
                        ),
                        TTSUpdateSettingsFrame(
                            service=self.tts,
                            delta=KokoroTTSService.Settings(
                                voice=selected.tts_voice,
                                language=selected.tts_language,
                            ),
                        ),
                    ]
                )
                if not await self.worker.flush_pipeline(timeout=timeout):
                    raise RuntimeError("Language settings could not be confirmed")
                expected_tts_language = self.tts.language_to_service_language(
                    Language(selected.tts_language)
                )
                if not (
                    self.stt.settings.language == selected.code
                    and self.llm.settings.system_instruction == instruction
                    and self.tts.settings.voice == selected.tts_voice
                    and self.tts.settings.language == expected_tts_language
                ):
                    raise RuntimeError("A service did not apply its language settings")
                if self.config["arcade"]["tools_enabled"]:
                    requests = getattr(self.bridge, "language_requests", None)
                    self.context.set_tools(arcade_tools(
                        selected.code, language_requests=bool(requests and requests.supported)))
                self.llm.response_language = selected.code
                if self.bridge is not None:
                    self.bridge.language = selected.code
                self.current = selected
                self.config["session_language"] = selected
                if self.prompt_state is not None:
                    self.prompt_state.set_language(selected.code)
                result = {
                    "ok": True,
                    "status": "applied",
                    "changed": True,
                    "previous_language": previous.code,
                    **self.state(),
                    "pending_language": None,
                }
                self._remember(message.msg_id, selected.code, result)
                await self._reply(message, result)
                logger.info(
                    "Runtime language changed {} -> {} voice={} request={}",
                    previous.code,
                    selected.code,
                    selected.tts_voice,
                    message.msg_id,
                )
        except asyncio.CancelledError:
            raise
        except Exception as error:
            logger.warning("Language change failed request={}: {}", message.msg_id, error)
            result = {
                "ok": False,
                "code": "language-change-failed" if updates_sent else "language-change-timeout",
                "message": str(error) or "Language change timed out.",
                "reconnect_required": updates_sent,
                **self.state(),
                "pending_language": None,
            }
            self._remember(message.msg_id, selected.code, result)
            await self._reply(message, result)
            if updates_sent:
                await self.worker.cancel()
        finally:
            self.pending = None
            self._request_id = None
            if not updates_sent or self.current is selected:
                self.gate.blocked = False

    async def close(self):
        self._closed = True
        task = self._request_task
        if task is not None and task is not asyncio.current_task():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self._request_task = None
