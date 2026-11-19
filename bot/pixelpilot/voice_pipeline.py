#
# Copyright (c) 2024–2025, Daily
#
# SPDX-License-Identifier: BSD 2-Clause License
#

"""Shared Whisper → Ollama → Kokoro conversation pipeline."""

import asyncio
import sys
from contextlib import AsyncExitStack
from typing import Any
from uuid import uuid4

from loguru import logger
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.observers.base_observer import BaseObserver
from pipecat.observers.loggers.metrics_log_observer import MetricsLogObserver
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker, ProcessorUnusablePolicy
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.processors.audio.vad_processor import VADProcessor
from pipecat.runner.types import RunnerArguments, SmallWebRTCRunnerArguments
from pipecat.services.kokoro.tts import KokoroTTSService
from pipecat.transports.base_transport import BaseTransport
from pipecat.turns.user_start import WakePhraseUserTurnStartStrategy
from pipecat.turns.user_stop import BaseUserTurnStopStrategy, SpeechTimeoutUserTurnStopStrategy
from pipecat.turns.user_turn_strategies import (
    UserTurnStrategies,
    default_user_turn_start_strategies,
)
from pipecat.workers.runner import WorkerRunner

from .arcade_tools import (
    ArcadeBridge,
    arcade_tools,
    claims_action,
    offer_tools,
    rescue_action,
)
from .conversation_logging import attach_conversation_logging
from .cuda_libraries import preload_cuda_libraries
from .follow_up_filter import FollowUpQuestionFilter
from .language_control import LanguageInputGate, RuntimeLanguageController
from .language_requests import LanguageRequests
from .localization import configure_session, say, session_language
from .player_context import PlayerContextController
from .prompts import system_instruction
from .pronunciation import respell_for_tts
from .services import (
    BoundedOllamaLLMService,
    ThreadedWhisperSTTService,
    check_ollama,
    warm_ollama,
)
from .session_prompt import SessionPromptState


class SessionPipeline(Pipeline):
    """Let the session retain fallback ownership if worker setup fails.

    The worker normally cleans the pipeline. A session-level fallback also
    covers constructor/attachment failures and errors in upstream worker setup,
    without releasing native resources twice after an ordinary conversation.
    """

    def __init__(
        self,
        *args,
        language_controller: RuntimeLanguageController | None = None,
        prompt_state: SessionPromptState | None = None,
        **kwargs,
    ):
        super().__init__(*args, **kwargs)
        self.language_controller = language_controller
        self.prompt_state = prompt_state
        self.context_controller: PlayerContextController | None = None
        self.language_requests: LanguageRequests | None = None
        self._cleanup_task: asyncio.Task[None] | None = None

    async def cleanup(self):
        if self._cleanup_task is None:
            self._cleanup_task = asyncio.create_task(self._cleanup_session())
        try:
            await asyncio.shield(self._cleanup_task)
        except asyncio.CancelledError:
            # A second cancellation must not release admission while native
            # processor cleanup still owns threads or GPU allocations.
            await self._cleanup_task
            raise

    async def _cleanup_session(self):
        if self.language_requests is not None:
            await self.language_requests.close()
        if self.context_controller is not None:
            self.context_controller.close()
        if self.language_controller is not None:
            await self.language_controller.close()
        await super().cleanup()


class SessionFailedError(RuntimeError):
    """The conversation failed after cleanup, so supervisors can detect failure."""


async def _load_in_thread(factory):
    """Keep signaling responsive and retain ownership if loading is cancelled.

    Native loading cannot be stopped by cancelling a Python future. Wait for it
    and clean up its result before releasing the admission slot.
    """
    pending = asyncio.create_task(asyncio.to_thread(factory))
    try:
        return await asyncio.shield(pending)
    except asyncio.CancelledError:
        try:
            loaded = await pending
            await loaded.cleanup()
        except Exception:
            logger.exception("Model cleanup after cancelled startup failed")
        raise


async def create_pipeline(transport: BaseTransport, config: dict[str, Any]) -> SessionPipeline:
    """Create independent services, turn handling, and conversation context."""
    async with AsyncExitStack() as cleanup:
        return await _create_pipeline(transport, config, cleanup)


async def _create_pipeline(transport, config, cleanup: AsyncExitStack) -> SessionPipeline:
    language = session_language(config)
    prompt_state = SessionPromptState(config["ollama"]["system_instruction"], language.code)
    whisper = config["whisper"]
    ollama = config["ollama"]
    kokoro = config["kokoro"]

    if whisper["device"] in ("cuda", "auto"):
        preload_cuda_libraries()
    stt = await _load_in_thread(
        lambda: ThreadedWhisperSTTService(
            settings=ThreadedWhisperSTTService.Settings(
                model=whisper["model"],
                language=language.code,
                hotwords=whisper["hotwords"],
                initial_prompt=language.stt_initial_prompt,
            ),
            device=whisper["device"],
            compute_type=whisper["compute_type"],
            max_segment_secs=whisper["max_segment_secs"],
            max_pending_segments=whisper["max_pending_segments"],
            # Local first-run decoding can exceed cloud-oriented defaults.
            # A finalized transcript short-circuits this conservative wait.
            ttfs_p99_latency=whisper["transcription_wait_secs"],
        )
    )
    cleanup.push_async_callback(stt.cleanup)

    async def pronounce(text: str, aggregation_type) -> str:
        return await respell_for_tts(text, aggregation_type, language=session_language(config).code)

    tts = await _load_in_thread(
        lambda: KokoroTTSService(
            # Cold local synthesis can exceed Pipecat's 3s context idle deadline.
            # Kokoro closes completed contexts explicitly, so this does not add
            # a playback delay after a successfully synthesized response.
            stop_frame_timeout_s=kokoro["audio_context_timeout_secs"],
            settings=KokoroTTSService.Settings(
                voice=language.tts_voice,
                language=language.tts_language,
                speed=kokoro["speed"],
            ),
            # English game names respelled for the French voice (speech only).
            text_transforms=[("*", pronounce)],
        )
    )
    cleanup.push_async_callback(tts.cleanup)
    vad = await _load_in_thread(lambda: SileroVADAnalyzer(params=VADParams(**config["vad"])))
    cleanup.push_async_callback(vad.cleanup)

    llm = BoundedOllamaLLMService(
        base_url=ollama["host"],
        limits=ollama,
        history=config["history"],
        tool_gate=offer_tools,
        response_language=language.code,
        prompt_state=prompt_state,
        action_rescue=rescue_action,
        action_fallback=lambda: say(session_language(config).code, "not_understood"),
        claims_action=claims_action,
        settings=BoundedOllamaLLMService.Settings(
            model=ollama["model"],
            system_instruction=system_instruction(ollama["system_instruction"], language.code),
            temperature=ollama["temperature"],
            max_tokens=ollama["max_tokens"],
        ),
    )
    cleanup.push_async_callback(llm.cleanup)

    start_strategies = default_user_turn_start_strategies()
    wake = config.get("wake", {})
    if wake.get("enabled", False):
        wake_strategy = WakePhraseUserTurnStartStrategy(
            phrases=wake["phrases"],
            timeout=wake["timeout"],
        )
        start_strategies.insert(0, wake_strategy)

        @wake_strategy.event_handler("on_wake_phrase_detected")
        async def on_wake_phrase_detected(strategy, phrase):
            logger.info("Wake phrase detected: {}", phrase)

        @wake_strategy.event_handler("on_wake_phrase_timeout")
        async def on_wake_phrase_timeout(strategy):
            logger.info("Wake phrase timed out — returning to idle")

    stop_strategies: list[BaseUserTurnStopStrategy]
    if config["turns"]["stop_strategy"] == "smart_turn":
        # This optional analyzer is also constructed off the event loop.
        from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3
        from pipecat.turns.user_stop import TurnAnalyzerUserTurnStopStrategy

        analyzer = await _load_in_thread(LocalSmartTurnAnalyzerV3)
        cleanup.push_async_callback(analyzer.cleanup)
        stop_strategies = [TurnAnalyzerUserTurnStopStrategy(turn_analyzer=analyzer)]
    else:
        stop_strategies = [
            SpeechTimeoutUserTurnStopStrategy(
                user_speech_timeout=config["turns"]["speech_timeout_secs"]
            )
        ]

    # Arcade tools act on the paired Unity client; their handlers ship with the schemas.
    context = (
        LLMContext(tools=arcade_tools(language.code))
        if config["arcade"]["tools_enabled"]
        else LLMContext()
    )
    aggregators = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(
            user_turn_stop_timeout=whisper["transcription_wait_secs"] + 5,
            # Reuse the VAD frames produced before segmented Whisper.
            user_turn_strategies=UserTurnStrategies(start=start_strategies, stop=stop_strategies),
        ),
    )

    user_aggregator = aggregators.user()
    assistant_aggregator = aggregators.assistant()
    attach_conversation_logging(
        user_aggregator,
        assistant_aggregator,
        enabled=config["logging"]["log_conversations"],
    )
    gate = LanguageInputGate()
    output = transport.output()
    language_controller = RuntimeLanguageController(
        config=config,
        gate=gate,
        stt=stt,
        llm=llm,
        tts=tts,
        context=context,
        user_aggregator=user_aggregator,
        output=output,
        prompt_state=prompt_state,
    )
    pipeline = SessionPipeline(
        [
            transport.input(),
            # Segmented Whisper needs speech boundaries before transcription.
            VADProcessor(vad_analyzer=vad),
            gate,
            stt,
            user_aggregator,
            llm,
            FollowUpQuestionFilter(fallback=lambda: say(session_language(config).code, "offer")),
            tts,
            output,
            assistant_aggregator,
        ],
        language_controller=language_controller,
        prompt_state=prompt_state,
    )
    # The assembled pipeline now owns processor and analyzer cleanup.
    cleanup.pop_all()
    return pipeline


async def run_bot(
    transport: BaseTransport,
    runner_args: RunnerArguments,
    config: dict[str, Any],
    *,
    observers: list[BaseObserver] | None = None,
) -> None:
    """Run one conversation until it ends, fails, or the client disconnects."""
    session_id = uuid4().hex[:12]
    if "session_language" not in config:
        config = configure_session(config, runner_args.body)
    with logger.contextualize(session_id=session_id):
        language = session_language(config)
        logger.info(
            "Session language={} source={} stt={} tts_language={} voice={}",
            language.code,
            language.source,
            language.code,
            language.tts_language,
            language.tts_voice,
        )
        await _run_session(transport, runner_args, config, session_id, observers)


async def _prepare_session_pipeline(transport, config) -> SessionPipeline:
    """Retain startup resources until the worker can take ownership of them."""
    pipeline: SessionPipeline | None = None
    warm_up: asyncio.Task[None] | None = None
    try:
        await check_ollama(config["ollama"])
        # Load the LLM alongside Whisper and Kokoro, not on the first question.
        warm_up = asyncio.create_task(warm_ollama(config["ollama"]))
        pipeline = await create_pipeline(transport, config)
        await warm_up
    except BaseException:
        if warm_up is not None:
            warm_up.cancel()
            await asyncio.gather(warm_up, return_exceptions=True)
        if pipeline is not None:
            try:
                await pipeline.cleanup()
            except Exception:
                logger.exception("Pipeline cleanup after cancelled startup failed")
        raise
    return pipeline


def _attach_client_controls(
    pipeline: SessionPipeline,
    worker: PipelineWorker,
    language_controller: RuntimeLanguageController,
    bridge: ArcadeBridge | None,
    config: dict[str, Any],
) -> None:
    language_controller.attach(worker, bridge)
    if pipeline.prompt_state is None:
        return

    extensions = config["player_context"]
    timeout = extensions["language_request_timeout_secs"]
    context_controller = PlayerContextController(
        pipeline.prompt_state,
        enabled=extensions["enabled"],
        language_enabled=bridge is not None and extensions["voice_language_requests"],
        language_timeout=timeout,
    )
    pipeline.context_controller = context_controller
    context_controller.attach(worker.rtvi)
    if bridge is None:
        return

    language_requests = LanguageRequests(
        context_controller=context_controller,
        runtime=language_controller,
        bridge=bridge,
        timeout=timeout,
    )
    pipeline.language_requests = language_requests
    bridge.language_requests = language_requests
    language_controller.llm.tools_provider = lambda: arcade_tools(
        language_controller.current.code,
        language_requests=language_requests.supported,
    )
    worker.rtvi.add_event_handler("on_client_message", language_requests.handle_message)


async def _run_session(transport, runner_args, config, session_id: str, observers=None) -> None:
    runner = None
    pipeline: SessionPipeline | None = None
    disconnected = False
    finished = False
    session_task = asyncio.current_task()
    assert session_task is not None

    if isinstance(runner_args, SmallWebRTCRunnerArguments):

        @transport.event_handler("on_client_connected")
        async def on_client_connected(transport, client):
            logger.info("WebRTC client connected")

        @transport.event_handler("on_client_disconnected")
        async def on_client_disconnected(transport, client):
            nonlocal disconnected
            if disconnected or finished:
                return
            disconnected = True
            logger.info("WebRTC client disconnected")
            if runner is None:
                # Native constructors finish and clean up before cancellation
                # leaves _load_in_thread(), so the admission slot stays owned.
                session_task.cancel()
            else:
                await runner.cancel()

    try:
        logger.info("Starting conversation {}", session_id)
        if isinstance(
            runner_args, SmallWebRTCRunnerArguments
        ) and runner_args.webrtc_connection.pc.connectionState in ("closed", "failed"):
            logger.info("WebRTC peer already closed; skipping model startup")
            return
        pipeline = await _prepare_session_pipeline(transport, config)
        observers = list(observers or [])
        language_controller = getattr(pipeline, "language_controller", None)
        if language_controller is not None:
            observers.append(language_controller)
        logging = config["logging"]
        if logging["metrics"]:
            observers.append(MetricsLogObserver())
        runtime = config["runtime"]
        arcade = config["arcade"]
        bridge = (
            ArcadeBridge(arcade["command_timeout_secs"], language=session_language(config).code)
            if arcade["tools_enabled"]
            else None
        )
        worker = PipelineWorker(
            pipeline,
            params=PipelineParams(
                audio_in_sample_rate=16000,
                audio_out_sample_rate=24000,
                enable_metrics=logging["metrics"],
                enable_usage_metrics=logging["metrics"],
                enable_heartbeats=True,
                heartbeats_monitor_secs=runtime["heartbeat_timeout_secs"],
            ),
            observers=observers,
            idle_timeout_secs=(
                runtime["webrtc_idle_timeout_secs"]
                if isinstance(runner_args, SmallWebRTCRunnerArguments)
                else None
            ),
            setup_timeout_secs=runtime["setup_timeout_secs"],
            start_timeout_secs=runtime["start_timeout_secs"],
            processor_unusable_policy=ProcessorUnusablePolicy.CANCEL,
            app_resources=bridge,
        )
        if bridge is not None:
            bridge.attach(worker.rtvi)
        if language_controller is not None:
            _attach_client_controls(pipeline, worker, language_controller, bridge, config)
        runner = WorkerRunner(
            handle_sigint=runner_args.handle_sigint,
            handle_sigterm=runner_args.handle_sigterm,
        )

        @runner.event_handler("on_ready")
        async def on_runner_ready(runner):
            # run() clears a pre-start cancellation. Retain a disconnect that
            # happened while add_workers() or runner setup yielded control.
            if disconnected:
                await runner.cancel()

        failures: list[str] = []
        pipeline_started = False

        @worker.event_handler("on_pipeline_started")
        async def on_pipeline_started(worker, frame):
            nonlocal pipeline_started
            pipeline_started = True
            if language_controller is not None:
                language_controller.ready.set()
            logger.info("Conversation {} is ready", session_id)

        @worker.event_handler("on_pipeline_finished")
        async def on_pipeline_finished(worker, frame):
            logger.info("Conversation {} stopped", session_id)

        @worker.event_handler("on_pipeline_error")
        async def on_pipeline_error(worker, frame):
            processor = frame.processor
            permanent = frame.fatal or (processor is not None and not processor.is_usable)
            logger.error(
                "Session {} processor={} category={} permanent={}: {}",
                session_id,
                processor,
                frame.category,
                permanent,
                frame.error,
            )
            if permanent:
                failures.append(frame.error)

        @worker.event_handler("on_heartbeat_timeout")
        async def on_heartbeat_timeout(worker):
            failures.append("Pipeline heartbeat timed out")
            logger.error("Conversation {} stalled; cancelling session", session_id)
            await runner.cancel()

        @worker.event_handler("on_setup_timeout")
        async def on_setup_timeout(worker, *args):
            failures.append("Pipeline setup timed out")

        @worker.event_handler("on_pipeline_timeout")
        async def on_pipeline_timeout(worker, *args):
            failures.append("Pipeline start timed out")

        @runner.event_handler("on_error")
        async def on_runner_error(runner, *args):
            failures.append("Worker startup failed")

        @worker.event_handler("on_idle_timeout")
        async def on_idle_timeout(worker):
            logger.info("Pipeline reached its inactivity timeout")

        await runner.add_workers(worker)
        await runner.run()
        if not pipeline_started and not disconnected and not failures:
            failures.append("Pipeline stopped before startup completed")
        if failures:
            raise SessionFailedError(f"Conversation {session_id} failed: {failures[0]}")
    except asyncio.CancelledError:
        if not disconnected:
            raise
    finally:
        finished = True
        if pipeline is not None:
            active_error = sys.exception()
            try:
                await pipeline.cleanup()
            except Exception:
                if active_error is None:
                    raise
                logger.exception("Pipeline cleanup after session failure failed")
