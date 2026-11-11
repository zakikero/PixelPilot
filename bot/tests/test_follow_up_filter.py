"""Follow-up questions after an answer are dropped; answers and clarifications pass."""

import unittest
from collections.abc import Callable

from pipecat.frames.frames import (
    InterruptionFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    LLMTextFrame,
)
from pipecat.tests.utils import run_test

from pixelpilot.follow_up_filter import FollowUpQuestionFilter


def chunks(text: str, size: int = 4) -> list[LLMTextFrame]:
    """Split like a streaming LLM, cutting words and punctuation arbitrarily."""
    return [LLMTextFrame(text[i : i + size]) for i in range(0, len(text), size)]


async def spoken(*responses: str, fallback: str | Callable[[], str] | None = None) -> str:
    frames = []
    for response in responses:
        frames += [LLMFullResponseStartFrame(), *chunks(response), LLMFullResponseEndFrame()]
    down, _ = await run_test(FollowUpQuestionFilter(fallback=fallback), frames_to_send=frames)
    return "".join(frame.text for frame in down if isinstance(frame, LLMTextFrame))


class FollowUpQuestionFilterTests(unittest.IsolatedAsyncioTestCase):
    async def test_trailing_question_is_dropped(self):
        text = await spoken(
            "Salut ! Moi, c'est l'agent Sea Wolf. Je peux t'expliquer un jeu. Quel jeu veux-tu jouer ?"
        )
        self.assertEqual(text, "Salut ! Moi, c'est l'agent Sea Wolf. Je peux t'expliquer un jeu. ")

    async def test_question_without_final_space_is_dropped_at_end(self):
        self.assertEqual(await spoken("Tu as 3 vies. Autre chose ?"), "Tu as 3 vies. ")

    async def test_clarifying_question_alone_is_kept(self):
        text = "Lequel des Sea Wolf veux-tu ? Classic, Reborn, Escape ou Hunt ?"
        self.assertEqual(await spoken(text), text)

    async def test_answers_are_unchanged(self):
        text = "Dans Sea Wolf Hunt, tu as 3 vies. Une partie dure 70 secondes."
        self.assertEqual(await spoken(text), text)

    async def test_each_response_is_judged_on_its_own(self):
        text = await spoken("Tu as 3 vies.", "Lequel veux-tu ?")
        self.assertEqual(text, "Tu as 3 vies.Lequel veux-tu ?")

    async def test_fallback_uses_the_current_language_for_each_reply(self):
        fallbacks = iter(["Sorry, I didn't understand.", "Désolé, je n'ai pas compris."])
        text = await spoken(
            "How can I help?", "Qu'est-ce que tu veux faire ?", fallback=lambda: next(fallbacks)
        )
        self.assertEqual(text, "Sorry, I didn't understand.Désolé, je n'ai pas compris.")

    async def test_interruption_discards_pending_text(self):
        frames = [
            LLMFullResponseStartFrame(),
            LLMTextFrame("Phrase coupée"),
            InterruptionFrame(),
            LLMFullResponseStartFrame(),
            LLMTextFrame("Nouvelle réponse."),
            LLMFullResponseEndFrame(),
        ]
        down, _ = await run_test(FollowUpQuestionFilter(), frames_to_send=frames)
        text = "".join(frame.text for frame in down if isinstance(frame, LLMTextFrame))
        self.assertEqual(text, "Nouvelle réponse.")


class GenericQuestionTests(unittest.IsolatedAsyncioTestCase):
    async def test_generic_offer_is_dropped_even_alone(self):
        for text in (
            "Qu'est-ce que tu veux faire ?",
            "Que veux-tu faire ?",
            "Autre chose ?",
            "Comment puis-je t'aider ?",
        ):
            with self.subTest(text=text):
                self.assertEqual(await spoken(text), "")

    async def test_generic_offer_before_an_answer_is_dropped(self):
        self.assertEqual(await spoken("Que veux-tu faire ? Tu as 3 vies."), "Tu as 3 vies.")

    async def test_reply_left_empty_says_not_understood(self):
        self.assertEqual(
            await spoken("Qu'est-ce que tu veux faire ?", fallback="Désolé, je n'ai pas compris."),
            "Désolé, je n'ai pas compris.",
        )

    async def test_useful_clarification_is_kept(self):
        text = "Quel Sea Wolf veux-tu lancer ? Classic, Reborn, Escape ou Hunt ?"
        self.assertEqual(await spoken(text, fallback="x"), text)


if __name__ == "__main__":
    unittest.main()
