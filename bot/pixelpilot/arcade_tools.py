"""Arcade actions the agent may request from the SeaWolf Unity client.

A command travels as an RTVI server message. Unity executes it and answers with
a correlated client message. A tool reports success only from that answer, so
the agent never claims an action the cabinet did not perform.

The spoken reply to an action is a fixed short confirmation built from that
answer. The LLM is not run again, so it cannot ramble or ask a follow-up.
"""

import asyncio
import re
from typing import Any
from uuid import uuid4

from loguru import logger
from pipecat.adapters.schemas.function_schema import FunctionSchema
from pipecat.adapters.schemas.tools_schema import ToolsSchema
from pipecat.frames.frames import FunctionCallResultProperties, TTSSpeakFrame
from pipecat.services.llm_service import FunctionCallParams

from .localization import MESSAGES, LanguageCode, say

COMMAND_TYPE = "seawolf-command"
RESULT_TYPE = "seawolf-command-result"

# Tool value -> title in the Unity game catalog (GameEntry.gameTitle).
GAMES = {
    "sea_wolf_classic": "Sea Wolf Classic",
    "sea_wolf_reborn": "Sea Wolf Reborn",
    "sea_wolf_escape": "Sea Wolf Escape",
    "sea_wolf_hunt": "Sea Wolf Hunt",
}
MENU = "menu"
VOLUME_MODES = {"regler": "set", "monter": "up", "baisser": "down", "couper": "mute"}

# A request for an action names one; questions about a game or its controls do not.
_ACTION = re.compile(
    r"\b(lance[rsz]?|lan[cç]ons|d[ée]marre[rsz]?|ouvre[rsz]?|ouvrir|jou(?:e|er|es|ez|ons)|"
    r"mets|mettre|monte[rsz]?|baisse[rsz]?|coupe[rsz]?|augmente[rsz]?|diminue[rsz]?|remets|"
    r"retour(?:ne[rsz]?)?|reviens|revenir|quitte[rsz]?|volume|menu|plus fort|moins fort|"
    r"trop fort|launch|start|play|open|mute|unmute|louder|quieter|turn (?:up|down|off|on)|"
    r"turn (?:the )?(?:volume|sound)|set|raise|lower|"
    r"increase|decrease|return|back|quit|exit)\b",
    re.IGNORECASE,
)
_QUESTION = re.compile(
    r"^\W*(comment|c'?est quoi|qu'?est[- ]ce|pourquoi|quels?|quelles?|combien|explique|"
    r"how|what|why|which)\b",
    re.IGNORECASE,
)
_IMPERATIVE = re.compile(
    r"\b(lance[rsz]?|d[ée]marre[rsz]?|ouvre[rsz]?|mets|monte[rsz]?|baisse[rsz]?|coupe[rsz]?|"
    r"launch|start|open|mute|unmute|set|raise|lower|increase|decrease)\b",
    re.IGNORECASE,
)


def wants_action(text: str) -> bool:
    """True when an utterance asks the cabinet to do something, not to explain."""
    if not _ACTION.search(text):
        return False
    if not _QUESTION.search(text):
        return True
    # A question about an action does not request that action. A separate
    # following imperative does ("How do I lower it? Lower it, please.").
    following = re.split(r"[?!.]", text, maxsplit=1)
    return len(following) == 2 and bool(_IMPERATIVE.search(following[1]))


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(str(part.get("text", "")) for part in content if isinstance(part, dict))
    return ""


def offer_tools(context: Any) -> bool:
    """Offer tools only to answer a new action request.

    After a tool result, the model must speak instead of calling a tool again.
    """
    messages = context.get_messages()
    last = messages[-1] if messages else None
    return (
        isinstance(last, dict)
        and last.get("role") == "user"
        and wants_action(_text(last.get("content")))
    )


class ArcadeBridge:
    """Send commands to the connected cabinet and wait for its correlated result."""

    def __init__(self, timeout_secs: float, *, language: LanguageCode = "fr"):
        self._timeout_secs = timeout_secs
        self.language: LanguageCode = language
        self._rtvi: Any = None
        self._pending: dict[str, asyncio.Future[dict[str, Any]]] = {}

    def attach(self, rtvi: Any) -> None:
        """Use the session's RTVI processor for commands and their results."""
        self._rtvi = rtvi

        @rtvi.event_handler("on_client_message")
        async def on_client_message(rtvi, message):
            if message.type == RESULT_TYPE:
                self.resolve(message.data)

    def resolve(self, data: Any) -> None:
        """Complete the pending command named by a client result, if any."""
        if not isinstance(data, dict):
            return
        future = self._pending.get(str(data.get("id")))
        if future is not None and not future.done():
            future.set_result(
                {"ok": data.get("ok") is True, "message": str(data.get("message") or "")}
            )

    async def send(self, action: str, **arguments: Any) -> dict[str, Any]:
        """Return the cabinet's result, or a failure if it is absent or silent."""
        if self._rtvi is None:
            return {"ok": False, "message": say(self.language, "disconnected")}
        command_id = uuid4().hex
        future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending[command_id] = future
        try:
            await self._rtvi.send_server_message(
                {"t": COMMAND_TYPE, "id": command_id, "action": action, **arguments}
            )
            result = await asyncio.wait_for(future, self._timeout_secs)
        except TimeoutError:
            result = {"ok": False, "message": say(self.language, "timeout")}
        finally:
            self._pending.pop(command_id, None)
        logger.info("Arcade command {} {}: {}", action, arguments, result)
        return result


def _bridge(params: FunctionCallParams) -> ArcadeBridge | None:
    bridge = params.app_resources
    return bridge if isinstance(bridge, ArcadeBridge) else None


def _language(params: FunctionCallParams) -> LanguageCode:
    bridge = _bridge(params)
    return bridge.language if bridge else getattr(params.llm, "response_language", "fr")


def _legacy_outcome(message: str, language: LanguageCode) -> str | None:
    """Render recognized legacy results; never speak arbitrary client text."""
    message = message.strip()
    for translations in MESSAGES.values():
        for key in ("disconnected", "timeout", "unknown_game", "unknown_volume", "missing_level"):
            if message == translations[key]:
                return say(language, key)
    for game in GAMES.values():
        if message.casefold() in {
            f"{game} est déjà lancé.".casefold(),
            f"{game} is already running.".casefold(),
        }:
            return say(language, "already_game", game=game)
    if message.casefold() in {
        "tu es déjà dans le menu.",
        "vous êtes déjà dans le menu.",
        "you are already in the menu.",
    }:
        return say(language, "already_menu")
    volume = re.fullmatch(
        r"(?:le )?volume (?:réglé à|set to) (\d{1,3})\s*(?:%|percent|pour cent)\.?",
        message,
        re.IGNORECASE,
    )
    if volume is not None and 0 <= int(volume[1]) <= 100:
        return say(language, "volume", level=int(volume[1]))
    if message.casefold() in {"le son est coupé.", "son coupé.", "the sound is muted."}:
        return say(language, "muted")
    return None


async def _finish(params: FunctionCallParams, result: dict[str, Any], success: str) -> None:
    """Record the result and speak one short sentence instead of running the LLM."""
    if result["ok"]:
        spoken = success
    else:
        language = _language(params)
        detail = _legacy_outcome(str(result.get("message", "")), language)
        spoken = f"{say(language, 'failed')} {detail or ''}".strip()
    await params.result_callback(result, properties=FunctionCallResultProperties(run_llm=False))
    await params.llm.push_frame(TTSSpeakFrame(spoken))


async def launch_game(params: FunctionCallParams) -> None:
    """Tool handler: launch a catalog game or return to the game menu."""
    bridge = _bridge(params)
    language = _language(params)
    game = params.arguments.get("jeu")
    if bridge is None:
        result = {"ok": False, "message": say(language, "disconnected")}
    elif game == MENU:
        result = await bridge.send("open_menu")
    elif game in GAMES:
        result = await bridge.send("launch_game", game=GAMES[game])
    else:
        result = {"ok": False, "message": say(language, "unknown_game")}
    outcome = _legacy_outcome(str(result.get("message", "")), language)
    if outcome:
        success = outcome
    elif str(result.get("message", "")).strip().casefold() not in {
        "",
        "fait",
        "done",
        "ok",
        "success",
        "succès",
    }:
        success = say(language, "done")
    elif game == MENU:
        success = say(language, "menu")
    else:
        success = say(language, "launch", game=GAMES.get(str(game), "Sea Wolf"))
    await _finish(params, result, success)


def _level(value: Any) -> int | None:
    """Accept the integer, float or numeric string a small model may produce."""
    if isinstance(value, bool) or value is None:
        return None
    try:
        level = round(float(str(value).strip().rstrip("%")))
    except (ValueError, OverflowError):
        return None
    return max(0, min(100, level))


async def set_volume(params: FunctionCallParams) -> None:
    """Tool handler: set, raise, lower or mute the cabinet volume."""
    bridge = _bridge(params)
    language = _language(params)
    mode = VOLUME_MODES.get(str(params.arguments.get("action")))
    level = _level(params.arguments.get("niveau"))
    if bridge is None:
        result = {"ok": False, "message": say(language, "disconnected")}
    elif mode is None:
        result = {"ok": False, "message": say(language, "unknown_volume")}
    elif mode == "set" and level is None:
        result = {"ok": False, "message": say(language, "missing_level")}
    else:
        arguments: dict[str, Any] = {"mode": mode}
        if level is not None and mode != "mute":
            arguments["level"] = level
        result = await bridge.send("set_volume", **arguments)
    outcome = _legacy_outcome(str(result.get("message", "")), language)
    if language == "fr" and outcome:
        success = f"D'accord. {outcome}"
    else:
        success = outcome or say(language, "volume_changed")
    await _finish(params, result, success)


def arcade_tools(language: LanguageCode = "fr") -> ToolsSchema:
    """Tools advertised to the LLM; handlers are registered with their schemas."""
    return ToolsSchema(
        standard_tools=[
            FunctionSchema(
                name="lancer_jeu",
                description=(
                    "Launch a cabinet game or return to the game menu. Use only for an explicit "
                    "request to play, launch, switch games, or return to the menu."
                    if language == "en"
                    else "Lance un jeu de la borne, ou revient au menu de sélection des jeux. "
                    "À utiliser seulement quand le joueur demande de jouer, lancer, ouvrir "
                    "ou changer de jeu, ou de revenir au menu."
                ),
                properties={
                    "jeu": {
                        "type": "string",
                        "enum": [*GAMES, MENU],
                        "description": (
                            "sea_wolf_classic = Sea Wolf Classic, sea_wolf_reborn = Sea Wolf Reborn, "
                            "sea_wolf_escape = Sea Wolf Escape, sea_wolf_hunt = Sea Wolf Hunt, "
                            + (
                                "menu = game selection menu."
                                if language == "en"
                                else "menu = menu de sélection des jeux."
                            )
                        ),
                    }
                },
                required=["jeu"],
                handler=launch_game,
            ),
            FunctionSchema(
                name="regler_volume",
                description=(
                    "Change the cabinet volume only when requested: set, raise, lower or mute it."
                    if language == "en"
                    else "Change le volume général de la borne. À utiliser seulement quand le joueur "
                    "demande de monter, baisser, couper ou régler le son."
                ),
                properties={
                    "action": {
                        "type": "string",
                        "enum": list(VOLUME_MODES),
                        "description": (
                            "regler = set volume to niveau; monter / baisser = raise / lower by "
                            "niveau points (20 if omitted); couper = mute."
                            if language == "en"
                            else "regler = mettre le volume à « niveau » ; monter / baisser = changer "
                            "de « niveau » points (20 si absent) ; couper = volume à 0."
                        ),
                    },
                    "niveau": {
                        "type": "integer",
                        "minimum": 0,
                        "maximum": 100,
                        "description": (
                            "Volume percentage. Required for regler."
                            if language == "en"
                            else "Pourcentage de volume. Obligatoire pour regler."
                        ),
                    },
                },
                required=["action"],
                handler=set_volume,
            ),
        ]
    )
