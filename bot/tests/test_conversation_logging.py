"""Final conversation logs use real Pipecat events without models or audio."""

import asyncio
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from loguru import logger
from pipecat.frames.frames import (
    InterruptionFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    TTSTextFrame,
)
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    AssistantTurnStoppedMessage,
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
    UserTurnMessageAddedMessage,
    UserTurnStoppedMessage,
)
from pipecat.turns.user_stop import SpeechTimeoutUserTurnStopStrategy
from pipecat.turns.user_turn_strategies import (
    UserTurnStrategies,
    default_user_turn_start_strategies,
)

from pixelpilot.conversation_logging import attach_conversation_logging


class ConversationLoggingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.context = LLMContext(
            messages=[
                {"role": "system", "content": "PRIVATE_SYSTEM_INSTRUCTIONS"},
                {"role": "user", "content": "PRIVATE_PREVIOUS_QUESTION"},
            ]
        )
        pair = LLMContextAggregatorPair(
            self.context,
            user_params=LLMUserAggregatorParams(
                user_turn_strategies=UserTurnStrategies(
                    start=default_user_turn_start_strategies(),
                    stop=[SpeechTimeoutUserTurnStopStrategy(user_speech_timeout=0.1)],
                )
            ),
        )
        self.user = pair.user()
        self.assistant = pair.assistant()
        self.records = []
        self.cleaned = False
        self.sink = logger.add(self.capture, level="DEBUG")

    def capture(self, message):
        record = dict(message.record)
        record["extra"] = dict(record["extra"])
        self.records.append(record)

    async def asyncTearDown(self):
        try:
            await self.flush_events()
        finally:
            logger.remove(self.sink)

    async def flush_events(self):
        if not self.cleaned:
            # Pipecat dispatches these handlers as tasks. Cleanup joins them
            # before the sink is inspected or removed.
            await asyncio.gather(self.user.cleanup(), self.assistant.cleanup())
            self.cleaned = True

    def info_records(self):
        return [record for record in self.records if record["level"].name == "INFO"]

    def info_messages(self):
        return [record["message"] for record in self.info_records()]

    async def user_message(self, content):
        await self.user._call_event_handler(
            "on_user_turn_message_added",
            UserTurnMessageAddedMessage(content=content, timestamp="2026-11-02T12:00:00Z"),
        )

    async def agent_message(self, content, *, interrupted=False):
        await self.assistant._call_event_handler(
            "on_assistant_turn_stopped",
            AssistantTurnStoppedMessage(
                content=content, interrupted=interrupted, timestamp="2026-11-02T12:00:01Z"
            ),
        )

    async def test_final_user_turn_is_logged_once_without_context_or_system_text(self):
        attach_conversation_logging(self.user, self.assistant, enabled=True)
        with logger.contextualize(session_id="session-user"):
            # A turn-stop event and final context-write event describe the
            # same turn; only the latter should produce the transcript line.
            await self.user._call_event_handler(
                "on_user_turn_stopped",
                None,
                UserTurnStoppedMessage(
                    content="Quels jeux sont disponibles ?", timestamp="2026-11-02T12:00:00Z"
                ),
            )
            await self.user_message("Quels jeux sont disponibles ?")
        await self.flush_events()
        self.assertEqual(self.info_messages(), ['USER: "Quels jeux sont disponibles ?"'])
        self.assertEqual(self.info_records()[0]["extra"]["session_id"], "session-user")
        all_messages = "\n".join(record["message"] for record in self.records)
        self.assertNotIn("PRIVATE_SYSTEM_INSTRUCTIONS", all_messages)
        self.assertNotIn("PRIVATE_PREVIOUS_QUESTION", all_messages)

    async def test_synthetic_tts_sentences_produce_one_completed_agent_turn(self):
        attach_conversation_logging(self.user, self.assistant, enabled=True)
        with (
            logger.contextualize(session_id="session-agent"),
            patch.object(self.assistant, "push_frame", new_callable=AsyncMock),
        ):
            await self.assistant._handle_llm_start(LLMFullResponseStartFrame())
            await self.assistant._handle_text(TTSTextFrame("Bonjour.", aggregated_by="sentence"))
            await self.assistant._handle_text(
                TTSTextFrame("Je peux t’aider.", aggregated_by="sentence")
            )
            await self.assistant._handle_llm_end(LLMFullResponseEndFrame())
            # A later end signal after the finalized turn must not duplicate it.
            await self.assistant._handle_llm_end(LLMFullResponseEndFrame())
        await self.flush_events()
        self.assertEqual(self.info_messages(), ['AGENT: "Bonjour. Je peux t’aider."'])
        self.assertEqual(self.info_records()[0]["extra"]["session_id"], "session-agent")
        last_message = self.context.get_messages()[-1]
        if not isinstance(last_message, dict):
            self.fail("The completed assistant turn was not written as a chat message")
        self.assertEqual(last_message.get("content"), "Bonjour. Je peux t’aider.")

    async def test_transcript_is_one_line_while_preserving_french_unicode(self):
        attach_conversation_logging(self.user, self.assistant, enabled=True)
        transcript = "Ça va ?\n\t\x1b[31mÉcoute\r\nligne\u2028suite\u2029fin\x7fdel\x85nel\x9bcsi"
        await self.user_message(transcript)
        await self.flush_events()
        [message] = self.info_messages()
        self.assertTrue(message.startswith("USER: "))
        self.assertEqual(json.loads(message.removeprefix("USER: ")), transcript)
        self.assertIn("Ça va", message)
        self.assertIn("Écoute", message)
        self.assertIn("\\n", message)
        self.assertIn("\\u001b", message)
        self.assertIn("\\u2028", message)
        self.assertIn("\\u2029", message)
        self.assertIn("\\u007f", message)
        self.assertIn("\\u0085", message)
        self.assertIn("\\u009b", message)
        self.assertFalse(
            any(ord(character) < 32 or 127 <= ord(character) <= 159 for character in message)
        )
        self.assertNotIn("\u2028", message)
        self.assertNotIn("\u2029", message)

    async def test_interruption_logs_only_aggregated_output_once(self):
        attach_conversation_logging(self.user, self.assistant, enabled=True)
        with patch.object(self.assistant, "push_frame", new_callable=AsyncMock):
            await self.assistant._handle_llm_start(LLMFullResponseStartFrame())
            await self.assistant._handle_text(
                TTSTextFrame("Voici le premier jeu.", aggregated_by="sentence")
            )
            await self.assistant._handle_interruptions(InterruptionFrame())
            await self.assistant._handle_llm_end(LLMFullResponseEndFrame())
        await self.flush_events()
        self.assertEqual(self.info_messages(), ['AGENT (interrupted): "Voici le premier jeu."'])

    async def test_empty_turns_are_skipped_but_empty_interruption_is_visible(self):
        attach_conversation_logging(self.user, self.assistant, enabled=True)
        await self.user_message("   \t")
        await self.agent_message("")
        await self.agent_message(" \r\n ")
        await self.agent_message("", interrupted=True)
        await self.flush_events()
        self.assertEqual(
            self.info_messages(), ["AGENT interrupted before any complete output text"]
        )

    async def test_disabled_logging_registers_no_handlers_and_emits_no_text(self):
        events = [
            (self.user, "on_user_turn_message_added"),
            (self.assistant, "on_assistant_turn_stopped"),
        ]
        before = [len(aggregator._event_handlers[event].handlers) for aggregator, event in events]
        attach_conversation_logging(self.user, self.assistant, enabled=False)
        after = [len(aggregator._event_handlers[event].handlers) for aggregator, event in events]
        self.assertEqual(after, before)
        await self.user_message("This must remain private")
        await self.agent_message("This reply must remain private", interrupted=True)
        await self.flush_events()
        self.assertEqual(self.info_messages(), [])
        all_messages = "\n".join(record["message"] for record in self.records)
        self.assertNotIn("must remain private", all_messages)

    async def test_scheduled_handlers_keep_their_own_session_context(self):
        attach_conversation_logging(self.user, self.assistant, enabled=True)
        with logger.contextualize(session_id="session-a"):
            await self.user_message("Bonjour")
        with logger.contextualize(session_id="session-b"):
            await self.agent_message("Salut")
        await self.flush_events()
        self.assertEqual(self.info_messages(), ['USER: "Bonjour"', 'AGENT: "Salut"'])
        self.assertEqual(
            [record["extra"]["session_id"] for record in self.info_records()],
            ["session-a", "session-b"],
        )


class ConsoleLoggingFormatTests(unittest.TestCase):
    def test_console_format_has_fallback_and_real_session_without_debug_noise(self):
        # configure_logging replaces process-global sinks, so exercise it in
        # a child process that imports no model or transport implementation.
        script = """
from pixelpilot import cli as bot
from loguru import logger
bot.configure_logging({"logging": {"level": "INFO"}})
logger.info("startup-probe")
logger.debug("hidden-debug-probe")
with logger.contextualize(session_id="session-console"):
    logger.info('USER: "Bonjour"')
    logger.info('AGENT: "Salut"')
"""
        result = subprocess.run(
            [sys.executable, "-c", script],
            cwd=Path(__file__).resolve().parents[1],
            env={**os.environ, "LOGURU_COLORIZE": "False"},
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = result.stderr.splitlines()
        self.assertEqual(len(lines), 3, result.stderr)
        self.assertRegex(lines[0], r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3} \| INFO")
        self.assertIn("session=- | startup-probe", lines[0])
        self.assertIn('session=session-console | USER: "Bonjour"', lines[1])
        self.assertIn('session=session-console | AGENT: "Salut"', lines[2])
        self.assertNotIn("hidden-debug-probe", result.stderr)
