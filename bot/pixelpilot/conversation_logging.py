"""Readable finalized conversation transcripts without dumping LLM context."""

import json

from loguru import logger
from pipecat.processors.aggregators.llm_response_universal import (
    AssistantTurnStoppedMessage,
    LLMAssistantAggregator,
    LLMUserAggregator,
    UserTurnMessageAddedMessage,
)


def _quoted_text(content: str | None) -> str | None:
    if not content or not content.strip():
        return None
    # Keep each transcript on one terminal line, including spoken newlines and
    # control characters, while retaining readable French and other Unicode.
    quoted = json.dumps(content.strip(), ensure_ascii=False)
    # JSON escapes C0 controls. Also escape terminal C1 controls and Unicode
    # line separators, which JSON otherwise leaves as literal characters.
    return "".join(
        f"\\u{ord(char):04x}" if 0x7F <= ord(char) <= 0x9F or char in "\u2028\u2029" else char
        for char in quoted
    )


def attach_conversation_logging(
    user_aggregator: LLMUserAggregator,
    assistant_aggregator: LLMAssistantAggregator,
    *,
    enabled: bool,
) -> None:
    """Log finalized user input and TTS-aligned agent output at INFO.

    The agent transcript comes from the aggregator after transport output. It
    describes server output, not confirmation that a remote speaker played it.
    Interrupted speech may not contain a partially played Kokoro sentence.
    """
    if not enabled:
        return

    @user_aggregator.event_handler("on_user_turn_message_added")
    async def on_user_message(aggregator, message: UserTurnMessageAddedMessage):
        text = _quoted_text(message.content)
        if text is not None:
            logger.info("USER: {}", text)

    @assistant_aggregator.event_handler("on_assistant_turn_stopped")
    async def on_agent_message(aggregator, message: AssistantTurnStoppedMessage):
        text = _quoted_text(message.content)
        if text is not None:
            label = "AGENT (interrupted)" if message.interrupted else "AGENT"
            logger.info("{}: {}", label, text)
        elif message.interrupted:
            logger.info("AGENT interrupted before any complete output text")
