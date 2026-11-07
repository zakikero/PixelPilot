"""Keep answers from ending with an unrequested follow-up question.

Small models tack "Qu'est-ce que tu veux faire ?" onto almost any answer, even
when told not to. This processor sits between the LLM and TTS, releases the
streamed text sentence by sentence, and drops a question that follows an
answer. A reply that is only a question, such as a clarification, still passes.
Dropped sentences are neither spoken nor kept in the conversation context.
"""

import re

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


class FollowUpQuestionFilter(FrameProcessor):
    """Drop questions that come after the answer within one LLM response."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._pending = ""
        self._answered = False

    def _reset(self) -> None:
        self._pending = ""
        self._answered = False

    async def _release(self, sentence: str, direction: FrameDirection) -> None:
        if not sentence.strip():
            return
        if sentence.rstrip().endswith("?"):
            if self._answered:
                logger.debug("Dropped follow-up question: {}", sentence.strip())
                return
        else:
            self._answered = True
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
            self._reset()
            await self.push_frame(frame, direction)
        else:
            await self.push_frame(frame, direction)
