"""Bound prompt growth without splitting a user's tool exchange."""

import json

from pipecat.processors.aggregators.llm_context import LLMContext


def trim_history(
    context: LLMContext,
    *,
    max_messages: int,
    max_characters: int,
    max_user_turns: int | None = None,
    forget_all: bool = False,
) -> int:
    """Drop oldest complete user turns; preserve instructions and the newest turn.

    ``max_user_turns`` keeps at most that many player turns (each with its replies
    and tool calls). ``forget_all`` keeps only the newest turn, for a conversation
    that has been idle.

    The character budget covers serialized messages, not tokenizer-specific tokens.
    An oversized newest turn is rejected instead of corrupting its content or tools.
    """
    messages = context.get_messages()
    prefix = []
    turns: list[list] = []
    for message in messages:
        if not isinstance(message, dict):
            raise ValueError("History budgeting requires standard chat messages")
        if message.get("role") in {"system", "developer"}:
            prefix.append(message)
        elif message.get("role") == "user":
            turns.append([message])
        elif turns:
            turns[-1].append(message)
        else:
            # A leading assistant/tool fragment cannot be replayed safely.
            continue

    def flatten():
        return prefix + [message for turn in turns for message in turn]

    if forget_all:
        turns = turns[-1:]
    elif max_user_turns is not None:
        turns = turns[-max_user_turns:]

    def fits(candidate):
        return (
            len(candidate) <= max_messages
            and len(json.dumps(candidate, ensure_ascii=False, separators=(",", ":")))
            <= max_characters
        )

    kept = flatten()
    while len(turns) > 1 and not fits(kept):
        turns.pop(0)
        kept = flatten()
    if not fits(kept):
        raise ValueError("The newest conversation turn exceeds the configured history budget")
    removed = len(messages) - len(kept)
    if removed:
        context.set_messages(kept)
    return removed
