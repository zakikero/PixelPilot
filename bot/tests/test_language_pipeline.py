"""Verify the real pipeline wires one language into every service, without loading models."""

import unittest
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, Mock, patch

from pipecat.processors.frame_processor import FrameProcessor
from pipecat.transports.base_transport import BaseTransport

from pixelpilot import voice_pipeline
from pixelpilot.localization import LanguageCode, configure_session, resolve_language, say
from pixelpilot.settings import load_config


class PipelineLanguageTests(unittest.IsolatedAsyncioTestCase):
    async def test_recognition_prompt_and_voice_agree_for_both_languages(self):
        for code, voice, locale, prompt_marker in (
            ("en", "af_heart", "en-US", "English (en)"),
            ("fr", "ff_siwis", "fr-FR", "French (fr)"),
        ):
            with self.subTest(language=code):
                config = configure_session(load_config(), {"language": code})
                config["whisper"]["device"] = "cpu"
                transport = cast(
                    BaseTransport, SimpleNamespace(input=FrameProcessor, output=FrameProcessor)
                )
                stt_settings = voice_pipeline.ThreadedWhisperSTTService.Settings
                tts_settings = voice_pipeline.KokoroTTSService.Settings
                llm_settings = voice_pipeline.BoundedOllamaLLMService.Settings
                with (
                    patch.object(voice_pipeline, "ThreadedWhisperSTTService") as stt,
                    patch.object(voice_pipeline, "KokoroTTSService") as tts,
                    patch.object(voice_pipeline, "BoundedOllamaLLMService") as llm,
                    patch.object(voice_pipeline, "SileroVADAnalyzer") as vad,
                ):
                    stt.Settings, tts.Settings, llm.Settings = (
                        stt_settings,
                        tts_settings,
                        llm_settings,
                    )
                    stt.return_value = FrameProcessor()
                    tts.return_value = FrameProcessor()
                    llm.return_value = FrameProcessor()
                    vad.return_value = SimpleNamespace(cleanup=AsyncMock())
                    pipeline = await voice_pipeline.create_pipeline(transport, config)
                    try:
                        self.assertEqual(stt.call_args.kwargs["settings"].language, code)
                        self.assertEqual(stt.call_args.kwargs["ttfs_p99_latency"], 30.0)
                        self.assertEqual(tts.call_args.kwargs["settings"].voice, voice)
                        self.assertEqual(tts.call_args.kwargs["settings"].language, locale)
                        self.assertEqual(tts.call_args.kwargs["stop_frame_timeout_s"], 30.0)
                        self.assertEqual(llm.call_args.kwargs["response_language"], code)
                        self.assertIn(
                            prompt_marker, llm.call_args.kwargs["settings"].system_instruction
                        )
                        pronounce = tts.call_args.kwargs["text_transforms"][0][1]
                        fallback = llm.call_args.kwargs["action_fallback"]
                        for selected, spoken_title in (
                            ("en", "Sea Wolf Hunt"),
                            ("fr", "Si Woulf Heunnte"),
                            ("en", "Sea Wolf Hunt"),
                        ):
                            config["session_language"] = resolve_language(
                                config, {"language": selected}
                            )
                            self.assertEqual(
                                await pronounce("Sea Wolf Hunt", "sentence"), spoken_title
                            )
                            self.assertEqual(
                                fallback(), say(cast(LanguageCode, selected), "not_understood")
                            )
                    finally:
                        await pipeline.cleanup()

    async def test_invalid_direct_runner_input_never_prepares_models(self):
        from pipecat.runner.types import RunnerArguments

        with (
            patch.object(voice_pipeline, "_prepare_session_pipeline") as prepare,
            self.assertRaisesRegex(ValueError, "Invalid language"),
        ):
            await voice_pipeline.run_bot(
                Mock(), RunnerArguments(body={"language": "de"}), load_config()
            )
        prepare.assert_not_called()
