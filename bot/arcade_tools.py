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
    r"trop fort|launch|start|play|open|mute|louder|quieter)\b",
    re.IGNORECASE,
)
_QUESTION = re.compile(
    r"^\W*(comment|c'?est quoi|qu'?est[- ]ce|pourquoi|quels?|quelles?|combien|explique|"
    r"how|what|why|which)\b",
    re.IGNORECASE,
)
_IMPERATIVE = re.compile(
    r"\b(lance[rsz]?|d[ée]marre[rsz]?|ouvre[rsz]?|mets|monte[rsz]?|baisse[rsz]?|coupe[rsz]?|"
    r"launch|start|open|mute)\b",
    re.IGNORECASE,
)


def wants_action(text: str) -> bool:
    """True when an utterance asks the cabinet to do something, not to explain."""
    if not _ACTION.search(text):
        return False
    return not _QUESTION.search(text) or bool(_IMPERATIVE.search(text))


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

    def __init__(self, timeout_secs: float):
        self._timeout_secs = timeout_secs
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
            return {"ok": False, "message": "La borne n'est pas connectée."}
        command_id = uuid4().hex
        future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending[command_id] = future
        try:
            await self._rtvi.send_server_message(
                {"t": COMMAND_TYPE, "id": command_id, "action": action, **arguments}
            )
            result = await asyncio.wait_for(future, self._timeout_secs)
        except TimeoutError:
            result = {"ok": False, "message": "La borne n'a pas répondu à temps."}
        finally:
            self._pending.pop(command_id, None)
        logger.info("Arcade command {} {}: {}", action, arguments, result)
        return result


def _bridge(params: FunctionCallParams) -> ArcadeBridge | None:
    bridge = params.app_resources
    return bridge if isinstance(bridge, ArcadeBridge) else None


def _speakable(message: str) -> str:
    """Unity's messages as Kokoro should read them."""
    return message.replace(" %", " pour cent").strip()


async def _finish(params: FunctionCallParams, result: dict[str, Any], success: str) -> None:
    """Record the result and speak one short sentence instead of running the LLM."""
    if result["ok"]:
        spoken = success
    else:
        spoken = f"Désolé, ça n'a pas marché. {_speakable(result['message'])}".strip()
    await params.result_callback(result, properties=FunctionCallResultProperties(run_llm=False))
    await params.llm.push_frame(TTSSpeakFrame(spoken))


def _already(result: dict[str, Any]) -> bool:
    return "déjà" in result.get("message", "")


async def launch_game(params: FunctionCallParams) -> None:
    """Tool handler: launch a catalog game or return to the game menu."""
    bridge = _bridge(params)
    game = params.arguments.get("jeu")
    if bridge is None:
        result = {"ok": False, "message": "La borne n'est pas connectée."}
    elif game == MENU:
        result = await bridge.send("open_menu")
    elif game in GAMES:
        result = await bridge.send("launch_game", game=GAMES[game])
    else:
        result = {"ok": False, "message": "Je ne connais pas ce jeu."}
    if _already(result):
        success = _speakable(result["message"])
    elif game == MENU:
        success = "D'accord, je retourne au menu."
    else:
        success = f"D'accord, je lance {GAMES.get(str(game), 'le jeu')}."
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
    mode = VOLUME_MODES.get(str(params.arguments.get("action")))
    level = _level(params.arguments.get("niveau"))
    if bridge is None:
        result = {"ok": False, "message": "La borne n'est pas connectée."}
    elif mode is None:
        result = {"ok": False, "message": "Réglage du volume inconnu."}
    elif mode == "set" and level is None:
        result = {"ok": False, "message": "Il faut un niveau entre 0 et 100."}
    else:
        arguments: dict[str, Any] = {"mode": mode}
        if level is not None and mode != "mute":
            arguments["level"] = level
        result = await bridge.send("set_volume", **arguments)
    success = f"D'accord. {_speakable(result['message'])}".strip()
    if success == "D'accord.":
        success = "D'accord, c'est fait."
    await _finish(params, result, success)


def arcade_tools() -> ToolsSchema:
    """Tools advertised to the LLM; handlers are registered with their schemas."""
    return ToolsSchema(
        standard_tools=[
            FunctionSchema(
                name="lancer_jeu",
                description=(
                    "Lance un jeu de la borne, ou revient au menu de sélection des jeux. "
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
                            "menu = menu de sélection des jeux."
                        ),
                    }
                },
                required=["jeu"],
                handler=launch_game,
            ),
            FunctionSchema(
                name="regler_volume",
                description=(
                    "Change le volume général de la borne. À utiliser seulement quand le joueur "
                    "demande de monter, baisser, couper ou régler le son."
                ),
                properties={
                    "action": {
                        "type": "string",
                        "enum": list(VOLUME_MODES),
                        "description": (
                            "regler = mettre le volume à « niveau » ; monter / baisser = changer "
                            "de « niveau » points (20 si absent) ; couper = volume à 0."
                        ),
                    },
                    "niveau": {
                        "type": "integer",
                        "minimum": 0,
                        "maximum": 100,
                        "description": "Pourcentage de volume. Obligatoire pour regler.",
                    },
                },
                required=["action"],
                handler=set_volume,
            ),
        ]
    )
