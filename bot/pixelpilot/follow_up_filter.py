"""Keep answers from ending with an unrequested follow-up question.

Small models tack "Qu'est-ce que tu veux faire ?" onto almost any answer, even
when told not to. This processor sits between the LLM and TTS, releases the
streamed text sentence by sentence, and drops a question that follows an
answer. A reply that is only a question, such as a clarification, still passes,
unless it is a generic offer ("Qu'est-ce que tu veux faire ?"), which is never
useful. A reply left empty by the filter becomes a neutral fallback sentence.
Dropped sentences are neither spoken nor kept in the conversation context.
"""

import re
from collections.abc import Callable

from loguru import logger
from pipecat.frames.frames import (
    Frame,
    InterruptionFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    LLMTextFrame,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

# A sentence ends with . ! ? or … followed by whitespace (French puts a space before ! and ?).
_SENTENCE = re.compile(r".*?[.!?…]+\s+", re.DOTALL)

# Open-ended offers that never help, even as the whole reply.
_GENERIC_QUESTION = re.compile(
    r"\b(?:qu'?est[- ]ce que|que|quoi)\s+(?:(?:tu|vous)\s+)?(?:veux|voulez|voudrais|voudriez|"
    r"souhaites|souhaitez|aimerais|aimeriez)(?:[- ](?:tu|vous))?\b|"
    r"\bautre chose\b|\b(?:comment|en quoi)\s+(?:puis|peux)[- ]je\b|"
    r"\b(?:tu veux|veux[- ]tu|voulez[- ]vous)\s+que je\b|"
    r"\b(?:as[- ]tu|tu as|avez[- ]vous)\s+besoin\b|\bje peux t'?aider\b|"
    r"\banything else\b|\bwhat (?:do|would) you (?:like|want)\b|\bhow can i help\b",
    re.IGNORECASE,
)


class FollowUpQuestionFilter(FrameProcessor):
    """Drop questions that come after the answer within one LLM response."""

    def __init__(self, *, fallback: str | Callable[[], str] | None = None, **kwargs):
        super().__init__(**kwargs)
        self._fallback = fallback
        self._pending = ""
        self._answered = False
        self._spoke = False
        self._dropped = False

    def _reset(self) -> None:
        self._pending = ""
        self._answered = False
        self._spoke = False
        self._dropped = False

    async def _release(self, sentence: str, direction: FrameDirection) -> None:
        if not sentence.strip():
            return
        if sentence.rstrip().endswith("?"):
            if self._answered or _GENERIC_QUESTION.search(sentence):
                logger.debug("Dropped follow-up question: {}", sentence.strip())
                self._dropped = True
                return
        else:
            self._answered = True
        self._spoke = True
        await self.push_frame(LLMTextFrame(sentence), direction)

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, LLMFullResponseStartFrame) or isinstance(frame, InterruptionFrame):
            self._reset()
            await self.push_frame(frame, direction)
        elif isinstance(frame, LLMTextFrame) and direction == FrameDirection.DOWNSTREAM:
            self._pending += frame.text
            while match := _SENTENCE.match(self._pending):
                self._pending = self._pending[match.end() :]
                await self._release(match.group(), direction)
        elif isinstance(frame, LLMFullResponseEndFrame):
            await self._release(self._pending, direction)
            if self._dropped and not self._spoke and self._fallback:
                fallback = self._fallback() if callable(self._fallback) else self._fallback
                await self.push_frame(LLMTextFrame(fallback), direction)
            self._reset()
            await self.push_frame(frame, direction)
        else:
            await self.push_frame(frame, direction)
