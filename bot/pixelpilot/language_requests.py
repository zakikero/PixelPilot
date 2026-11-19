"""Spoken preference requests; completion runs outside LLM/tool tasks."""

import asyncio
import re
import time
import unicodedata
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from loguru import logger
from pipecat.frames.frames import TTSSpeakFrame
from pydantic import ValidationError

from .localization import say
from .player_context import LANGUAGE_CAPABILITY, ReplyCache, VoiceLanguageResult, bounded_payload


def language_intent(text: str) -> str | None:
    """Return en/fr, ambiguous/unsupported, or None; only explicit player intent."""
    plain = "".join(
        c for c in unicodedata.normalize("NFD", text.lower()) if unicodedata.category(c) != "Mn"
    ).replace("’", "'")
    if any(mark in plain for mark in ('"', "“", "”", "«", "»")) or re.search(
        r"\b(don'?t|do not|not|never|pas|jamais|translate|traduire|traduction|say .* in)\b", plain
    ):
        return None
    plain = re.sub(r"^(?:hey|ok|salut) (?:sea|see) ?wolf[ ,:!]+", "", plain.strip())
    direct = re.fullmatch(
        r"(?:(?:in|en) (?:english|french|anglais|francais)(?:[ ,]+(?:please|s'il te plait|s'il vous plait))?|"
        r"(?:english|french|anglais|francais)[ ,]+(?:please|s'il te plait|s'il vous plait))[.!?]*",
        plain,
    )
    action = re.search(
        r"^(?:(?:please|s'il te plait|s'il vous plait)[ ,]+|(?:can|could|would) (?:you|we) |"
        r"i (?:want|would like) you to |(?:peux[- ]tu|pouvez[- ]vous|tu peux|vous pouvez|"
        r"est-ce que tu peux|est-ce que vous pouvez) (?:me |nous )?|je (?:veux|voudrais) que tu )*"
        r"(?:speak|talk|respond|reply|answer|switch|change|use|parle[rsz]?|"
        r"repond(?:s|ez|re)?|parler|passe[rz]?|change[rz]?|utilise[rz]?|basculer|bascule)\b",
        plain,
    )
    if not (action or direct) or not re.search(
        r"\b(english|french|anglais|francais|language|langue|spanish|espagnol|german|allemand)\b",
        plain,
    ):
        return None
    targets = []
    if re.search(r"\b(english|anglais)\b", plain):
        targets.append("en")
    if re.search(r"\b(french|francais)\b", plain):
        targets.append("fr")
    if re.search(r"\b(spanish|espagnol|german|allemand)\b", plain):
        return "unsupported"
    return targets[0] if len(targets) == 1 else "ambiguous"


@dataclass
class LanguageOperation:
    command_id: str
    language: str
    deadline: float
    settled: bool = False
    cancelled: bool = False
    revision: int | None = None
    notification: VoiceLanguageResult | None = None
    evidence: dict[str, str] = field(default_factory=dict)
    messages: dict[str, Any] = field(default_factory=dict)
    payloads: dict[str, str] = field(default_factory=dict)
    decision: dict | None = None


class LanguageRequests:
    def __init__(self, *, context_controller, runtime, bridge, timeout=360.0):
        self.context = context_controller
        self.runtime = runtime
        self.bridge = bridge
        self.timeout = timeout
        self.active: LanguageOperation | None = None
        self.sequence = 0
        self._task: asyncio.Task | None = None
        self._cache = ReplyCache()
        self._closed = False
        runtime.result_listeners.append(self.record_runtime_result)

    @property
    def supported(self):
        return LANGUAGE_CAPABILITY in self.context.enabled and not self._closed

    def record_runtime_result(self, request_id, language, result):
        op = self.active
        if op is not None and result.get("ok") is True and result.get("status") == "applied":
            if len(op.evidence) >= 128:
                op.cancelled = True
                logger.warning("Language operation evidence limit reached")
            else:
                op.evidence[request_id] = language

    async def request(self, language):
        current = self.runtime.current.code
        if language not in ("en", "fr"):
            return {"ok": False, "code": "invalid-language"}, say(current, "language_choice"), None
        if not self.supported:
            return (
                {"ok": False, "code": "unsupported-capability"},
                say(current, "language_unavailable"),
                None,
            )
        if self.active is not None:
            return (
                {"ok": False, "code": "language-request-busy"},
                say(current, "language_busy"),
                None,
            )
        self.sequence += 1
        op = LanguageOperation(uuid4().hex, language, time.monotonic() + self.timeout)
        self.active = op
        self._task = asyncio.create_task(self._drive(op))
        result = {}
        for _ in range(2):
            try:
                result = await self.bridge.send_command(
                    "set_language",
                    request_id=op.command_id,
                    language=language,
                    context_epoch=self.context.epoch,
                    sequence=self.sequence,
                )
            except asyncio.CancelledError:
                op.cancelled = True
                raise
            if result.get("code") != "command-timeout":
                break
        if result.get("ok") is True:
            revision = result.get("settings_revision")
            if (
                result.get("status") != "setting-accepted"
                or result.get("language") != language
                or type(revision) is not int
                or not 0 <= revision <= 9007199254740991
            ):
                op.cancelled = True
                return {"ok": False, "code": "invalid-setting-result"}, say(current, "failed"), op
            op.revision = revision
        elif result.get("code") != "command-timeout":
            op.cancelled = True
            return result, say(current, "failed"), op
        # An unacknowledged setting may have been saved. Wait for independently
        # verified final completion instead of falsely claiming it was unchanged.
        return {"ok": True, "status": "pending", "command_id": op.command_id}, None, op

    def settle(self, op):
        if op is not None:
            op.settled = True

    async def handle_message(self, rtvi, message):
        if self._closed or message.type != "voice-language-result":
            return
        if not isinstance(message.msg_id, str) or not 1 <= len(message.msg_id) <= 128:
            return
        if not bounded_payload(message.data):
            await rtvi.send_server_response(message, {"ok": False, "code": "invalid-payload"})
            return
        cached = self._cache.lookup(message.msg_id, message.data)
        if cached is not None:
            await rtvi.send_server_response(message, cached)
            return
        try:
            result = VoiceLanguageResult.model_validate(message.data)
        except (ValidationError, ValueError, TypeError):
            await rtvi.send_server_response(message, {"ok": False, "code": "invalid-payload"})
            return
        op = self.active
        if (
            op is None
            or result.context_epoch != self.context.epoch
            or result.command_id != op.command_id
            or result.language != op.language
        ):
            await rtvi.send_server_response(message, {"ok": False, "code": "expired-operation"})
            return
        body = ReplyCache.fingerprint(message.data)
        if message.msg_id in op.payloads and op.payloads[message.msg_id] != body:
            await rtvi.send_server_response(message, {"ok": False, "code": "request-id-conflict"})
            return
        if len(op.messages) >= 32 and message.msg_id not in op.messages:
            await rtvi.send_server_response(
                message, {"ok": False, "code": "too-many-notifications"}
            )
            return
        op.messages[message.msg_id] = message
        op.payloads[message.msg_id] = body
        # Supersession/failure cannot be overwritten by an earlier applied retry.
        if op.notification is None or op.notification.status == "applied":
            op.notification = result
        if op.decision is not None:
            await self._reply(message, op.decision)

    async def _reply(self, message, decision):
        self._cache.remember(message.msg_id, message.data, decision)
        await self.runtime.rtvi.send_server_response(message, decision)

    async def _drive(self, op):
        decision = {"ok": False, "status": "expired", "code": "language-request-unconfirmed"}
        try:
            while not self._closed and time.monotonic() < op.deadline:
                if op.cancelled:
                    decision = {"ok": False, "status": "expired", "code": "cancelled-operation"}
                    break
                final = op.notification
                if final is not None and op.settled:
                    if final.status != "applied":
                        if (
                            final.status == "failed"
                            and not self.runtime._busy()
                            and self.runtime.pending is None
                        ):
                            await self.runtime.llm.push_frame(
                                TTSSpeakFrame(say(self.runtime.current.code, "language_failed"))
                            )
                        decision = {"ok": True, "status": final.status}
                        break
                    if op.revision is not None and final.settings_revision != op.revision:
                        decision = {"ok": False, "code": "settings-revision-conflict"}
                        break
                    if (
                        op.evidence.get(final.runtime_request_id) == op.language
                        and self.runtime.current.code == op.language
                        and self.runtime.pending is None
                        and self.runtime.ready.is_set()
                        and not self.runtime._busy()
                    ):
                        # No wait inside the originating tool/generation. This is
                        # the success commit point; later intents are subsequent work.
                        decision = {"ok": True, "status": "confirmation-queued"}
                        op.decision = decision
                        await self.runtime.llm.push_frame(
                            TTSSpeakFrame(say(self.runtime.current.code, "language_applied"))
                        )
                        break
                await asyncio.sleep(0.02)
            op.decision = decision
            if decision.get("status") == "expired":
                logger.warning(
                    "Language request {} expired; normal synchronization continues", op.command_id
                )
            for message in list(op.messages.values()):
                await self._reply(message, decision)
        finally:
            if self.active is op:
                self.active = None

    async def close(self):
        if self._closed:
            return
        self._closed = True
        self.runtime.result_listeners.remove(self.record_runtime_result)
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
        self.active = None
