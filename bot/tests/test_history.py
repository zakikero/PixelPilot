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
