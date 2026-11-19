"""History limits preserve whole turns and reject an oversized current turn."""

import unittest

from pipecat.processors.aggregators.llm_context import LLMContext, LLMContextMessage

from pixelpilot.history import trim_history


class HistoryTests(unittest.TestCase):
    def test_old_turn_and_all_of_its_tools_are_removed_together(self):
        instruction: LLMContextMessage = {"role": "system", "content": "Stay helpful"}
        recent: LLMContextMessage = {"role": "user", "content": "New question"}
        context = LLMContext(
            messages=[
                instruction,
                {"role": "user", "content": "Old question"},
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "call1",
                            "type": "function",
                            "function": {"name": "time", "arguments": "{}"},
                        }
                    ],
                },
                {"role": "tool", "tool_call_id": "call1", "content": "noon"},
                {"role": "assistant", "content": "It is noon"},
                recent,
            ]
        )
        removed = trim_history(context, max_messages=4, max_characters=1000)
        self.assertEqual(removed, 4)
        self.assertEqual(context.get_messages(), [instruction, recent])

    def test_character_limit_also_removes_old_turns(self):
        recent: LLMContextMessage = {"role": "user", "content": "hello"}
        context = LLMContext(
            messages=[
                {"role": "user", "content": "x" * 2000},
                {"role": "assistant", "content": "Old reply"},
                recent,
            ]
        )
        trim_history(context, max_messages=24, max_characters=1000)
        self.assertEqual(context.get_messages(), [recent])

    def test_oversized_current_turn_is_not_silently_truncated(self):
        messages: list[LLMContextMessage] = [{"role": "user", "content": "x" * 2000}]
        context = LLMContext(messages=messages.copy())
        with self.assertRaisesRegex(ValueError, "newest conversation turn"):
            trim_history(context, max_messages=24, max_characters=1000)
        self.assertEqual(context.get_messages(), messages)

    def test_long_session_stays_bounded(self):
        context = LLMContext()
        for index in range(1000):
            context.add_message({"role": "user", "content": f"Question {index}"})
            trim_history(context, max_messages=24, max_characters=24000)
            self.assertLessEqual(len(context.get_messages()), 24)
            context.add_message({"role": "assistant", "content": "A short reply"})
        self.assertLessEqual(len(context.get_messages()), 25)


def _conversation(turns: int) -> LLMContext:
    messages: list[LLMContextMessage] = [{"role": "system", "content": "Tu es l'agent Sea Wolf."}]
    for index in range(turns):
        messages.append({"role": "user", "content": f"question {index}"})
        messages.append({"role": "assistant", "content": f"réponse {index}"})
    messages.append({"role": "user", "content": "dernière question"})
    return LLMContext(messages=messages)


class PlayerTurnLimitTests(unittest.TestCase):
    def test_keeps_the_last_player_turns(self):
        context = _conversation(6)
        trim_history(context, max_messages=200, max_characters=100000, max_user_turns=4)
        messages = context.get_messages()
        users = [
            message["content"]
            for message in messages
            if isinstance(message, dict) and message["role"] == "user"
        ]
        self.assertEqual(users, ["question 3", "question 4", "question 5", "dernière question"])
        self.assertEqual(messages[0], {"role": "system", "content": "Tu es l'agent Sea Wolf."})

    def test_idle_conversation_keeps_only_the_newest_turn(self):
        context = _conversation(3)
        trim_history(context, max_messages=200, max_characters=100000, forget_all=True)
        self.assertEqual(
            context.get_messages(),
            [
                {"role": "system", "content": "Tu es l'agent Sea Wolf."},
                {"role": "user", "content": "dernière question"},
            ],
        )


class IdleResetTests(unittest.TestCase):
    def test_idle_after_the_delay_only(self):
        from unittest.mock import patch

        from pixelpilot.services import BoundedOllamaLLMService

        llm = object.__new__(BoundedOllamaLLMService)
        llm._idle_reset_secs = 120.0
        llm._last_turn_at = None
        with patch("pixelpilot.services.time.monotonic", side_effect=[0.0, 60.0, 181.0, 200.0]):
            self.assertFalse(llm._idle())  # first turn
            self.assertFalse(llm._idle())  # 60 s later
            self.assertTrue(llm._idle())  # 121 s later
            self.assertFalse(llm._idle())  # 19 s later
