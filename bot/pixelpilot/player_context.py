"""Validated, connection-scoped player state; never conversation history."""

import json
from collections import OrderedDict
from collections.abc import Callable
from typing import Annotated, Any, Literal
from uuid import uuid4

from loguru import logger
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

GameId = Literal["sea_wolf_classic", "sea_wolf_reborn", "sea_wolf_escape", "sea_wolf_hunt"]
Identifier = Annotated[str, Field(min_length=1, max_length=128)]
Revision = Annotated[int, Field(ge=0, le=9007199254740991)]
CONTEXT_CAPABILITY = "player-context-v1"
LANGUAGE_CAPABILITY = "voice-language-request-v1"
CAPABILITIES = "player-context-capabilities"
SET_CONTEXT = "set-player-context"
GET_CONTEXT = "get-player-context"
GAME_REGISTRY_VERSION = 1


class ProtocolModel(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    @field_validator("version", mode="before", check_fields=False)
    @classmethod
    def integer_version(cls, value):
        if type(value) is not int:
            raise ValueError("version must be an integer")
        return value


class PlayerContext(ProtocolModel):
    location: Literal["unknown", "launcher", "transitioning", "in_game"] = "unknown"
    launcher_view: Literal["hub", "game_selection", "other"] | None = None
    game_id: GameId | None = None
    target_game_id: GameId | None = None
    previous_game_id: GameId | None = None
    cause_command_id: Identifier | None = None

    @model_validator(mode="after")
    def consistent_location(self):
        if (self.location == "in_game") != (self.game_id is not None):
            raise ValueError("Only in_game requires game_id")
        if (self.location == "launcher") != (self.launcher_view is not None):
            raise ValueError("Only launcher requires launcher_view")
        if self.location != "transitioning" and (
            self.target_game_id is not None or self.previous_game_id is not None
        ):
            raise ValueError("Transition game fields require transitioning")
        return self


class SetPlayerContext(PlayerContext):
    version: Literal[1]
    context_epoch: Identifier
    revision: Revision


class ClientCapabilities(ProtocolModel):
    version: Literal[1]
    supported: Annotated[list[Identifier], Field(max_length=16)]


class VoiceLanguageResult(ProtocolModel):
    command_id: Identifier
    context_epoch: Identifier
    settings_revision: Revision
    language: Literal["en", "fr"]
    status: Literal["applied", "failed", "superseded"]
    runtime_request_id: Identifier | None = None
    code: Identifier | None = None

    @model_validator(mode="after")
    def evidence_required(self):
        if self.status == "applied" and self.runtime_request_id is None:
            raise ValueError("Applied language requires runtime_request_id")
        return self


def bounded_payload(data: Any) -> bool:
    try:
        return len(json.dumps(data, ensure_ascii=False).encode("utf-8")) <= 4096
    except (ValueError, TypeError):
        return False


class ReplyCache:
    """A bounded replay horizon; callers enforce their own revision high water."""

    def __init__(self):
        self.entries: OrderedDict[str, tuple[str, dict]] = OrderedDict()

    @staticmethod
    def fingerprint(data: Any) -> str:
        return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)

    def lookup(self, request_id: str, data: Any) -> dict | None:
        if request_id not in self.entries:
            return None
        body, result = self.entries[request_id]
        if body != self.fingerprint(data):
            return {"ok": False, "code": "request-id-conflict"}
        return dict(result)

    def remember(self, request_id: str, data: Any, result: dict):
        self.entries[request_id] = (self.fingerprint(data), dict(result))
        while len(self.entries) > 32:
            self.entries.popitem(last=False)


class PlayerContextController:
    def __init__(self, prompt_state, *, enabled=True, language_enabled=False, language_timeout=360.0,
                 on_capabilities: Callable[[], None] | None = None):
        self.prompt_state = prompt_state
        self.epoch = uuid4().hex
        self.revision: int | None = None
        self.enabled: frozenset[str] = frozenset()
        self._available = set()
        self.language_timeout = language_timeout
        if enabled:
            self._available.add(CONTEXT_CAPABILITY)
        if language_enabled:
            self._available.add(LANGUAGE_CAPABILITY)
        self._on_capabilities = on_capabilities
        self._cache = ReplyCache()
        self._closed = False
        self._negotiated = False

    def state(self) -> dict:
        return {"context_epoch": self.epoch, "revision": self.revision,
                "status": "applied" if self.revision is not None else "unknown",
                **self.prompt_state.context.model_dump()}

    def attach(self, rtvi):
        rtvi.add_event_handler("on_client_message", self.handle_message)

    async def handle_message(self, rtvi, message):
        if self._closed or message.type not in {CAPABILITIES, SET_CONTEXT, GET_CONTEXT}:
            return
        if not isinstance(message.msg_id, str) or not 1 <= len(message.msg_id) <= 128:
            return
        result = self.apply(message.type, message.msg_id, message.data)
        await rtvi.send_server_response(message, result)

    def apply(self, kind: str, request_id: str, data: Any) -> dict:
        if not bounded_payload(data):
            return {"ok": False, "code": "invalid-payload"}
        if kind == GET_CONTEXT:
            if data != {}:
                return {"ok": False, "code": "invalid-payload"}
            return {"ok": True, **self.state()}
        try:
            if kind == CAPABILITIES:
                caps = ClientCapabilities.model_validate(data)
                cached = self._cache.lookup(request_id, data)
                if cached is not None:
                    return cached
                # Negotiation is immutable for a peer; replay cannot downgrade it.
                selected = frozenset(self._available.intersection(caps.supported))
                if self._negotiated and selected != self.enabled:
                    return {"ok": False, "code": "capabilities-already-negotiated"}
                self.enabled = selected
                self._negotiated = True
                if self._on_capabilities:
                    self._on_capabilities()
                result = {"ok": True, "version": 1, "enabled": sorted(self.enabled),
                          "context_epoch": self.epoch, "game_registry_version": GAME_REGISTRY_VERSION,
                          "language_request_timeout_secs": self.language_timeout}
                self._cache.remember(request_id, data, result)
                return result
            packet = SetPlayerContext.model_validate(data)
            if CONTEXT_CAPABILITY not in self.enabled:
                return {"ok": False, "code": "unsupported-capability"}
            if packet.context_epoch != self.epoch:
                return {"ok": False, "code": "stale-epoch"}
            if self.revision is not None and packet.revision < self.revision:
                return {"ok": False, "code": "stale-context", **self.state()}
            cached = self._cache.lookup(request_id, data)
            if cached is not None:
                return cached
            context = PlayerContext.model_validate(packet.model_dump(exclude={
                "version", "context_epoch", "revision"}))
            if packet.revision == self.revision and context != self.prompt_state.context:
                return {"ok": False, "code": "revision-conflict", **self.state()}
            self.prompt_state.set_context(context, revision=packet.revision)
            self.revision = packet.revision
            logger.info("Player context revision={} location={} game={}",
                        self.revision, context.location, context.game_id)
            result = {"ok": True, "status": "applied", "revision": self.revision,
                      "context_epoch": self.epoch}
            self._cache.remember(request_id, data, result)
            return result
        except (ValidationError, TypeError, ValueError):
            return {"ok": False, "code": "invalid-payload"}

    def close(self):
        self._closed = True
        self.enabled = frozenset()
        self.prompt_state.set_context(PlayerContext())
