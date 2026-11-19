"""Two-stage voice actions cannot keep the runtime controller busy themselves."""

import asyncio
import unittest
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

from pipecat.processors.aggregators.llm_context import LLMContext

from pixelpilot.arcade_tools import arcade_tools, offer_tools, player_command, resolve_command
from pixelpilot.language_requests import LanguageRequests, language_intent
from pixelpilot.localization import say
from pixelpilot.player_context import CAPABILITIES, LANGUAGE_CAPABILITY, PlayerContextController
from pixelpilot.session_prompt import SessionPromptState


class LanguageIntentTests(unittest.TestCase):
    def test_explicit_requests_and_negative_examples(self):
        for text, target in (
            ("Speak English", "en"),
            ("Parle français", "fr"),
            ("Peux-tu parler anglais ?", "en"),
            ("Please switch to French", "fr"),
            ("Réponds en anglais", "en"),
            ("Change language", "ambiguous"),
            ("En français, s'il te plaît", "fr"),
            ("In English please.", "en"),
            ("Est-ce que tu peux me parler français ?", "fr"),
            ("I would like you to speak English", "en"),
            ("Speak Spanish", "unsupported"),
        ):
            with self.subTest(text=text):
                self.assertEqual(language_intent(text), target)
                command = resolve_command(text)
                assert command is not None
                self.assertEqual(command.tool, "changer_langue")
        for text in (
            "Do not speak French",
            "Ne parle pas anglais",
            'Say "speak French"',
            "How do you say English in French?",
            "The game is in French",
            "Speak softly",
        ):
            self.assertIsNone(language_intent(text), text)

    def test_language_choice_after_clarification_is_an_action(self):
        context = LLMContext(
            [
                {"role": "user", "content": "Change language"},
                {"role": "assistant", "content": say("fr", "language_choice")},
                {"role": "user", "content": "English"},
            ]
        )
        command = player_command(context)
        assert command is not None
        self.assertEqual(command.arguments, {"language": "en"})
        self.assertTrue(offer_tools(context))

    def test_capability_controls_advertised_schema(self):
        self.assertNotIn("changer_langue", [t.name for t in arcade_tools().standard_tools])
        for language in ("fr", "en"):
            tool = next(
                t
                for t in arcade_tools(language, language_requests=True).standard_tools
                if t.name == "changer_langue"
            )
            self.assertEqual(tool.properties["language"]["enum"], ["en", "fr"])


class LanguageRequestTests(unittest.IsolatedAsyncioTestCase):
    requests: Any  # Fault-injected runtime and private task synchronization.

    async def asyncSetUp(self):
        self.busy = True
        self.runtime = SimpleNamespace(
            current=SimpleNamespace(code="en"),
            pending=None,
            ready=asyncio.Event(),
            result_listeners=[],
            _busy=lambda: self.busy,
            llm=SimpleNamespace(push_frame=AsyncMock()),
            rtvi=SimpleNamespace(send_server_response=AsyncMock()),
        )
        self.runtime.ready.set()
        self.context = PlayerContextController(
            SessionPromptState("facts", "en"), language_enabled=True
        )
        self.context.apply(CAPABILITIES, "caps", {"version": 1, "supported": [LANGUAGE_CAPABILITY]})
        self.bridge = SimpleNamespace(
            send_command=AsyncMock(
                return_value={
                    "ok": True,
                    "status": "setting-accepted",
                    "language": "en",
                    "settings_revision": 7,
                }
            )
        )
        self.requests = LanguageRequests(
            context_controller=self.context, runtime=self.runtime, bridge=self.bridge, timeout=0.5
        )
        self.addAsyncCleanup(self.requests.close)

    def completion(self, op, *, status="applied", request_id="final"):
        return SimpleNamespace(
            type="voice-language-result",
            msg_id=request_id,
            data={
                "command_id": op.command_id,
                "context_epoch": self.context.epoch,
                "language": "en",
                "settings_revision": 7,
                "status": status,
                "runtime_request_id": "runtime-one" if status == "applied" else None,
            },
        )

    async def test_tool_returns_before_runtime_idle_then_confirms_exactly_once(self):
        result, spoken, op = await asyncio.wait_for(self.requests.request("en"), 0.2)
        self.assertTrue(result["ok"])
        self.assertIsNone(spoken)
        final = self.completion(op)
        # Lost runtime ACK may be recovered by query; independent evidence is retained.
        self.requests.record_runtime_result("runtime-one", "en", {"ok": True, "status": "applied"})
        await self.requests.handle_message(self.runtime.rtvi, final)
        self.requests.settle(op)
        await asyncio.sleep(0.04)
        self.runtime.llm.push_frame.assert_not_awaited()
        self.busy = False
        await asyncio.wait_for(self.requests._task, 0.3)
        self.assertEqual(
            self.runtime.llm.push_frame.await_args.args[0].text, "I now speak English."
        )
        await self.requests.handle_message(self.runtime.rtvi, final)
        self.runtime.llm.push_frame.assert_awaited_once()

    async def test_supersession_cancels_deferred_confirmation(self):
        _, _, op = await self.requests.request("en")
        self.requests.settle(op)
        self.requests.record_runtime_result("runtime-one", "en", {"ok": True, "status": "applied"})
        await self.requests.handle_message(self.runtime.rtvi, self.completion(op))
        await self.requests.handle_message(
            self.runtime.rtvi, self.completion(op, status="superseded", request_id="newer")
        )
        self.busy = False
        await asyncio.wait_for(self.requests._task, 0.3)
        self.runtime.llm.push_frame.assert_not_awaited()

    async def test_missing_runtime_evidence_expires_without_success(self):
        self.requests.timeout = 0.06
        _, _, op = await self.requests.request("en")
        self.requests.settle(op)
        await self.requests.handle_message(self.runtime.rtvi, self.completion(op))
        self.busy = False
        await asyncio.wait_for(self.requests._task, 0.3)
        self.runtime.llm.push_frame.assert_not_awaited()
        self.assertIsNone(self.requests.active)

    async def test_lost_acceptance_reuses_id_and_unknown_final_cannot_confirm(self):
        self.bridge.send_command.side_effect = [
            {"ok": False, "code": "command-timeout"},
            {"ok": True, "status": "setting-accepted", "language": "en", "settings_revision": 7},
        ]
        _, _, op = await self.requests.request("en")
        calls = self.bridge.send_command.await_args_list
        self.assertEqual(calls[0].kwargs["request_id"], calls[1].kwargs["request_id"])
        bad = self.completion(op)
        bad.data["context_epoch"] = "old"
        await self.requests.handle_message(self.runtime.rtvi, bad)
        self.assertIsNone(op.notification)

    async def test_disconnect_cancels_pending_completion(self):
        _, _, op = await self.requests.request("en")
        self.requests.settle(op)
        await self.requests.close()
        self.runtime.llm.push_frame.assert_not_awaited()
        # close is idempotent as pipeline cleanup may own a fallback path.
