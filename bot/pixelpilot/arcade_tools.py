"""Arcade actions the agent may request from the SeaWolf Unity client.

A command travels as an RTVI server message. Unity executes it and answers with
a correlated client message. A tool reports success only from that answer, so
the agent never claims an action the cabinet did not perform.

The spoken reply to an action is a fixed short confirmation built from that
answer. The LLM is not run again, so it cannot ramble or ask a follow-up.

The LLM decides every action. A small local model sometimes answers
"je lance le jeu" in text instead of calling the tool, then invents what happens
next, so a deterministic parser backs it up (see services.py):
- if it called no tool, a clear request ("lance Sea Wolf Hunt", "monte le son",
  "un jeu au hasard") is executed anyway;
- otherwise its reply is spoken as usual (the player may just be chatting),
  unless it claims an action it did not perform ("je lance le jeu"), which is
  replaced by "not understood";
- when it did call a tool, only the tool's one-sentence confirmation is spoken;
- if it called a tool with arguments that contradict what the player clearly
  said (asked for Hunt, model chose Escape), the player's words win.

The previous exchange also counts (see player_command): "lance-le" launches the
one game the agent just recommended, "un autre" another game than the one just
launched, and a bare game name answers "Lequel ?". A launch naming no game is
never guessed, and the menu is never chosen unasked.
"""

import asyncio
import random
import re
import unicodedata
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

from loguru import logger
from pipecat.adapters.schemas.function_schema import FunctionSchema
from pipecat.adapters.schemas.tools_schema import ToolsSchema
from pipecat.frames.frames import FunctionCallResultProperties, TTSSpeakFrame
from pipecat.services.llm_service import FunctionCallParams

from .language_requests import language_intent
from .localization import MESSAGES, LanguageCode, say

COMMAND_TYPE = "seawolf-command"
RESULT_TYPE = "seawolf-command-result"

# Spoken when an action request cannot be resolved into a cabinet command.
NOT_UNDERSTOOD = "Désolé, je n'ai pas compris."
WHICH_GAME = "Lequel : Classic, Reborn, Escape ou Hunt ?"
# A launch whose game could not be understood; the player's next answer launches it.
GAME_NOT_UNDERSTOOD = (
    "Désolé, je n'ai pas compris quel jeu. Tu as le choix entre Classic, Reborn, Escape et Hunt."
)
# Found in GAME_NOT_UNDERSTOOD, WHICH_GAME and the matching tool result.
_GAME_CHOICE_MARKERS = ("Classic, Reborn, Escape",)
# Replaces a reply that was only a generic offer ("Qu'est-ce que tu veux faire ?").
OFFER = "Je peux t'expliquer un jeu ou le lancer pour toi."

# Tool value -> title in the Unity game catalog (GameEntry.gameTitle).
GAMES = {
    "sea_wolf_classic": "Sea Wolf Classic",
    "sea_wolf_reborn": "Sea Wolf Reborn",
    "sea_wolf_escape": "Sea Wolf Escape",
    "sea_wolf_hunt": "Sea Wolf Hunt",
}
MENU = "menu"
# A host's send-off after a launch confirmation, picked at random.
CHEERS = {
    "sea_wolf_classic": [
        "Retour en 1976, vise juste !",
        "Que la nostalgie soit avec toi !",
        "Bonne chasse, capitaine !",
    ],
    "sea_wolf_reborn": [
        "Bonne chasse, capitaine !",
        "Vise juste et fais exploser le record !",
        "Amuse-toi bien, la flotte ennemie t’attend !",
    ],
    "sea_wolf_escape": [
        "Fonce, le monstre est déjà derrière toi !",
        "Garde ton sang-froid, et bonne fuite !",
        "Ne te retourne pas, amuse-toi bien !",
    ],
    "sea_wolf_hunt": [
        "Bonne pêche, et surveille les sous-marins !",
        "Ouvre l’œil tout autour de toi, bonne chasse !",
        "Amuse-toi bien, la mer est à toi !",
    ],
}
ENGLISH_CHEERS = {
    "sea_wolf_classic": [
        "Back to 1976. Aim well!",
        "May nostalgia be with you!",
        "Happy hunting, captain!",
    ],
    "sea_wolf_reborn": [
        "Happy hunting, captain!",
        "Aim well and beat the record!",
        "Have fun. The enemy fleet awaits!",
    ],
    "sea_wolf_escape": [
        "Go! The monster is already behind you!",
        "Stay calm and make your escape!",
        "Keep moving and have fun!",
    ],
    "sea_wolf_hunt": [
        "Happy fishing. Watch out for submarines!",
        "Keep an eye all around you. Happy hunting!",
        "Have fun out there!",
    ],
}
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
    if language_intent(text) is not None:
        return True
    if not _ACTION.search(text):
        plain = _plain(text)
        return bool(_CORRECTION.search(plain)) and any(
            alias.search(plain) for alias in _GAME_ALIASES.values()
        )
    if not _QUESTION.search(text):
        return True
    following = re.split(r"[?!.]", text, maxsplit=1)
    return len(following) == 2 and bool(_IMPERATIVE.search(following[1]))


# --- Deterministic parsing of clear requests -------------------------------------------------
# Patterns run on lowercase text without accents. Game names include the distortions
# Whisper produces for English titles in French speech.
_GAME_ALIASES = {
    "sea_wolf_classic": re.compile(r"\bclassi(?:c|que)s?\b"),
    "sea_wolf_reborn": re.compile(r"\b(?:re|ri|free|fri)[- ]?b(?:o|ou|a)u?rne?s?\b"),
    "sea_wolf_escape": re.compile(r"\bes?[ck]ap(?:e|es)?\b"),
    "sea_wolf_hunt": re.compile(r"\bh(?:e|o)?u?nte?s?\b"),
}
_SEA_WOLF = re.compile(r"\b(?:sea|see|si|c|n\.?c\.?)[- ]?wol(?:f|ves?)\b|\bseawolf\b")
_LAUNCH = re.compile(
    r"\b(?:lance[rsz]?|lancons|demarre[rsz]?|ouvre[rsz]?|ouvrir|jou(?:e|er|es|ez|ons)|mets|"
    r"launch|start|play|open)\b"
)
_MENU = re.compile(
    r"\bmenu\b|\bretour(?:ne[rsz]?)?\b|\breviens\b|\brevenir\b|\bquitte[rsz]?\b|\bgo back\b"
)
_SOUND = re.compile(r"\b(?:volume|son|sons|fort|bruit|sound|loud(?:er)?|quiet(?:er)?|mute)\b")
_MUTE = re.compile(r"\b(?:coupe[rsz]?|mute|silence|eteins)\b")
_UP = re.compile(
    r"\b(?:monte[rsz]?|augmente[rsz]?|plus fort|hausse[rsz]?|louder|turn (?:it )?up)\b"
)
_DOWN = re.compile(
    r"\b(?:baisse[rsz]?|diminue[rsz]?|moins fort|trop fort|quieter|turn (?:it )?down)\b"
)
_NUMBER = re.compile(r"\b(\d{1,3})\s*(?:%|pour ?cents?|percent)?")
_CORRECTION = re.compile(r"\bj'?ai dit\b|\bje voulais\b|\bplutot\b|\bi said\b|\binstead\b")
_RANDOM = re.compile(
    r"\bhasard\b|\bau pif\b|\bn'?importe (?:le)?quel\b|\brandom\b|\bsurprends[- ]moi\b|"
    r"\bchoisis\b|\bchoisir\b|\bpick\b|\bwhatever\b"
)


# The model claiming to act ("je lance Sea Wolf Hunt", "je vais monter le son").
_CLAIMED_ACTION = re.compile(
    r"\bje (?:te |vous )?(?:lance|relance|demarre|ouvre|mets|remets|monte|baisse|coupe|regle|"
    r"retourne|reviens|ramene|emmene)\b|"
    r"\bje vais (?:te |vous )?(?:lancer|relancer|demarrer|ouvrir|mettre|remettre|monter|baisser|"
    r"couper|regler|retourner|revenir|ramener|emmener)\b|"
    r"\blancement\b|\bc'?est parti\b|\bvolume (?:est )?(?:regle|monte|baisse|a \d)|"
    r"\bson (?:est )?coupe\b|\bi(?:'ll| will|'m| am) (?:launch|start|open|turn|mute|set)"
)


def claims_action(text: str) -> bool:
    """True when a reply says it performs a cabinet action (only a tool can)."""
    return bool(_CLAIMED_ACTION.search(_plain(text))) or bool(re.search(
        r"\b(?:i (?:now |will |can )?(?:speak|switch|respond)|je (?:parle|passe|reponds))\b",
        _plain(text)))


@dataclass(frozen=True)
class ArcadeCommand:
    """A request resolved without the LLM: a tool and its arguments, or a clarification."""

    tool: str  # "lancer_jeu", "regler_volume" or "preciser"
    arguments: dict[str, Any]
    # The parser picked the game itself ("au hasard"): never overrides the model's pick.
    picked: bool = False


def _plain(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text.lower())
    return "".join(c for c in decomposed if unicodedata.category(c) != "Mn")


def resolve_command(text: str) -> ArcadeCommand | None:
    """Turn a clear action request into a command; None when unsure.

    Unsure requests go to the LLM, which may still call a tool. Mixed requests
    (a game and the volume, or two games) are never guessed.
    """
    target = language_intent(text)
    if target is not None:
        return ArcadeCommand("changer_langue", {"language": target})
    if not wants_action(text):
        return None
    plain = _plain(text)
    games = [game for game, alias in _GAME_ALIASES.items() if alias.search(plain)]
    sound = bool(_SOUND.search(plain)) or bool(_MUTE.search(plain))

    if sound and not games:
        level_match = _NUMBER.search(plain)
        level = int(level_match.group(1)) if level_match else None
        if _MUTE.search(plain):
            return ArcadeCommand("regler_volume", {"action": "couper"})
        if _UP.search(plain) or _DOWN.search(plain):
            action = "monter" if _UP.search(plain) else "baisser"
            arguments: dict[str, Any] = {"action": action}
            if level is not None:
                arguments["niveau"] = level
            return ArcadeCommand("regler_volume", arguments)
        if level is not None:
            return ArcadeCommand("regler_volume", {"action": "regler", "niveau": level})
        return None

    if sound or len(games) > 1:
        return None
    if len(games) == 1 and (
        _LAUNCH.search(plain) or _SEA_WOLF.search(plain) or _CORRECTION.search(plain)
    ):
        return ArcadeCommand("lancer_jeu", {"jeu": games[0]})
    if not games and _MENU.search(plain):
        return ArcadeCommand("lancer_jeu", {"jeu": MENU})
    if not games and _LAUNCH.search(plain) and _RANDOM.search(plain):
        return ArcadeCommand("lancer_jeu", {"jeu": random.choice(list(GAMES))}, picked=True)
    sea_wolf = _SEA_WOLF.search(plain)
    if not games and _LAUNCH.search(plain) and sea_wolf and not _misheard_name(plain, sea_wolf):
        return ArcadeCommand("preciser", {})
    return None


def _misheard_name(plain: str, sea_wolf: re.Match) -> bool:
    """A word follows "Sea Wolf" ("Sea Wolf Freeborn"): a game name the parser missed."""
    return re.search(r"[a-z]{3,}", plain[sea_wolf.end() :]) is not None


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(str(part.get("text", "")) for part in content if isinstance(part, dict))
    return ""


def last_user_text(context: Any) -> str | None:
    """Text of the newest message when it is the player's, else None."""
    messages = context.get_messages()
    last = messages[-1] if messages else None
    if isinstance(last, dict) and last.get("role") == "user":
        return _text(last.get("content"))
    return None


def last_player_request(context: Any) -> str | None:
    """Text of the player's newest message, even after the model's tool call was appended."""
    for message in reversed(context.get_messages()):
        if isinstance(message, dict) and message.get("role") == "user":
            return _text(message.get("content"))
    return None


def _previous_exchange(context: Any) -> list[dict]:
    """The agent's messages (replies, tool calls, results) before the newest request."""
    messages = [m for m in context.get_messages() if isinstance(m, dict)]
    users = [i for i, m in enumerate(messages) if m.get("role") == "user"]
    if not users:
        return []
    start = users[-2] + 1 if len(users) > 1 else 0
    return messages[start : users[-1]]


def last_agent_text(context: Any) -> str | None:
    """The agent's last spoken reply before the player's newest message."""
    for message in reversed(_previous_exchange(context)):
        text = _text(message.get("content"))
        if message.get("role") == "assistant" and text.strip():
            return text
    return None


# "Un autre !" right after a launch: another game than the one just launched.
_ANOTHER = re.compile(r"\b(?:un autre|une autre|autre jeu|un different|another|next|suivant)\b")


def last_launched_game(context: Any) -> str | None:
    """The game launched in answer to the previous request, if any."""
    for message in reversed(_previous_exchange(context)):
        texts = [_text(message.get("content"))]
        for call in message.get("tool_calls") or []:
            function = call.get("function", {}) if isinstance(call, dict) else {}
            if function.get("name") == "lancer_jeu":
                texts.append(str(function.get("arguments", "")))
        for text in texts:
            for game, name in GAMES.items():
                if game in text or f"lance {name}" in text or f"Lancement de {name}" in text:
                    return game
    return None


def asked_which_game(context: Any) -> bool:
    """True when the agent's answer to the previous request asked which game."""
    return any(
        marker in _text(message.get("content"))
        for message in _previous_exchange(context)
        for marker in _GAME_CHOICE_MARKERS
    )


# Words that describe a game without naming it ("le jeu avec les poissons"):
# the model may then pick the game itself.
_DESCRIPTION = re.compile(
    r"\b(?:poissons?|harpon|peche|360|virtuel(?:le)?|vr|immersi(?:f|ve)|monstre|fuir|fuite|"
    r"echapp\w*|obstacles?|course|original|ancien|vieux|retro|1976|nostalgi\w*|3d|moderne|"
    r"nouveau|nouvelle|graphismes?)\b"
)


def player_command(context: Any, *, guard: bool = True) -> ArcadeCommand | None:
    """``resolve_command`` for the newest request, using the agent's previous reply.

    "Lance-le" after the agent recommended one game launches that game. A launch
    that names no game, asks for none at random and follows no single
    recommendation is never guessed: the player is asked which game. Without
    ``guard`` (no tool was called), such a request is left to the model's reply.
    """
    text = last_player_request(context)
    if text is None:
        return None
    previous = last_agent_text(context)
    if previous and any(say(code, "language_choice") in previous for code in ("en", "fr")):
        choice = _plain(text).strip(" .?!,\t\n")
        target = {"english": "en", "anglais": "en", "french": "fr", "francais": "fr"}.get(choice)
        if target:
            return ArcadeCommand("changer_langue", {"language": target})
    command = resolve_command(text)
    plain = _plain(text)
    games = [game for game, alias in _GAME_ALIASES.items() if alias.search(plain)]
    if command is None and len(games) == 1 and asked_which_game(context):
        # "Reborn", answering "Lequel : Classic, Reborn, Escape ou Hunt ?"
        return ArcadeCommand("lancer_jeu", {"jeu": games[0]})
    # Short requests only: "j'ai dit un autre et tu n'as rien répondu" is a complaint.
    if command is None and not games and _ANOTHER.search(plain) and len(plain.split()) <= 6:
        launched = last_launched_game(context)
        if launched is not None:
            others = [game for game in GAMES if game != launched]
            return ArcadeCommand("lancer_jeu", {"jeu": random.choice(others)})
    if command is not None or not wants_action(text):
        return command
    if not _LAUNCH.search(plain) or _SOUND.search(plain) or _MENU.search(plain):
        return None
    if games:
        return None  # Several games: the model's choice is checked elsewhere.
    sea_wolf = _SEA_WOLF.search(plain)
    if sea_wolf and _misheard_name(plain, sea_wolf):
        # "Sea Wolf Freeborn": a misheard game name the model may still recognize.
        return None
    previous = last_agent_text(context)
    named = (
        [game for game, alias in _GAME_ALIASES.items() if alias.search(_plain(previous))]
        if previous
        else []
    )
    if len(named) == 1:
        return ArcadeCommand("lancer_jeu", {"jeu": named[0]})
    if not guard or _DESCRIPTION.search(plain):
        return None
    return ArcadeCommand("preciser", {})


def offer_tools(context: Any) -> bool:
    """Offer tools only to answer a new action request.

    After a tool result, the model must speak instead of calling a tool again.
    """
    text = last_user_text(context)
    if text is None:
        return False
    if wants_action(text):
        return True
    command = player_command(context, guard=False)
    return command is not None and command.tool in {"lancer_jeu", "changer_langue"}


class ArcadeBridge:
    """Send commands to the connected cabinet and wait for its correlated result."""

    def __init__(self, timeout_secs: float, *, language: LanguageCode = "fr"):
        self._timeout_secs = timeout_secs
        self.language: LanguageCode = language
        self.language_requests: Any = None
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
                {"ok": data.get("ok") is True, "message": str(data.get("message") or ""),
                 **{key: data[key] for key in ("status", "language", "settings_revision", "code")
                    if key in data}}
            )

    async def send(self, action: str, **arguments: Any) -> dict[str, Any]:
        """Return the cabinet's result, or a failure if it is absent or silent."""
        return await self.send_command(action, **arguments)

    async def send_command(self, action: str, *, request_id=None, **arguments: Any) -> dict[str, Any]:
        """An explicit request ID lets a new language operation safely replay acceptance."""
        if self._rtvi is None:
            return {"ok": False, "message": say(self.language, "disconnected")}
        command_id = request_id or uuid4().hex
        future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending[command_id] = future
        try:
            await self._rtvi.send_server_message(
                {"t": COMMAND_TYPE, "id": command_id, "action": action, **arguments}
            )
            result = await asyncio.wait_for(future, self._timeout_secs)
        except TimeoutError:
            result = {"ok": False, "code": "command-timeout", "message": say(self.language, "timeout")}
        finally:
            self._pending.pop(command_id, None)
        logger.info("Arcade command {} {}: {}", action, arguments, result)
        return result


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
            f"{game} est introuvable dans ce build.".casefold(),
            f"{game} is unavailable in this build.".casefold(),
        }:
            return say(language, "game_missing_build", game=game)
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


def _spoken(result: dict[str, Any], success: str, language: LanguageCode) -> str:
    if result["ok"]:
        return success
    detail = _legacy_outcome(str(result.get("message", "")), language)
    return f"{say(language, 'failed')} {detail or ''}".strip()


async def perform_launch(
    bridge: "ArcadeBridge | None", game: Any, *, language: LanguageCode = "fr"
) -> tuple[dict[str, Any], str]:
    """Execute a launch and localize its result using the active session language."""
    language = bridge.language if bridge else language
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
    cheers = CHEERS if language == "fr" else ENGLISH_CHEERS
    if result["ok"] and game in cheers and success == say(language, "launch", game=GAMES[game]):
        success += " " + random.choice(cheers[game])
    return result, _spoken(result, success, language)


def _level(value: Any) -> int | None:
    """Accept the integer, float or numeric string a small model may produce."""
    if isinstance(value, bool) or value is None:
        return None
    try:
        level = round(float(str(value).strip().rstrip("%")))
    except (ValueError, OverflowError):
        return None
    return max(0, min(100, level))


async def perform_volume(
    bridge: "ArcadeBridge | None", action: Any, niveau: Any, *, language: LanguageCode = "fr"
) -> tuple[dict[str, Any], str]:
    """Execute a volume change and localize its result using the active language."""
    language = bridge.language if bridge else language
    mode = VOLUME_MODES.get(str(action))
    level = _level(niveau)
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
    return result, _spoken(result, success, language)


def _bridge(params: FunctionCallParams) -> ArcadeBridge | None:
    bridge = params.app_resources
    return bridge if isinstance(bridge, ArcadeBridge) else None


async def _finish(params: FunctionCallParams, result: dict[str, Any], spoken: str) -> None:
    """Record the result and speak one short sentence instead of running the LLM."""
    await params.result_callback(result, properties=FunctionCallResultProperties(run_llm=False))
    await params.llm.push_frame(TTSSpeakFrame(spoken))


def _checked_arguments(params: FunctionCallParams, tool: str) -> dict[str, Any]:
    """The model's arguments, unless the player clearly asked for something else."""
    arguments = dict(params.arguments or {})
    context = getattr(params, "context", None)
    text = last_player_request(context) if context is not None else None
    command = player_command(context) if text else None
    if command is not None and command.tool == "preciser" and tool == "lancer_jeu":
        logger.warning(
            "Model chose {} {} but the player named no game: {!r}", tool, arguments, text
        )
        return {"jeu": None}
    if (
        tool == "lancer_jeu"
        and arguments.get("jeu") == MENU
        and text
        and not _MENU.search(_plain(text))
        and (command is None or command.arguments.get("jeu") != MENU)
    ):
        logger.warning("Model chose the menu but the player did not ask for it: {!r}", text)
        return {"jeu": None, "unclear": True}
    if (
        command is not None
        and command.tool == tool
        and not command.picked
        and command.arguments != arguments
    ):
        logger.warning(
            "Model chose {} {} but the player said {!r}; using {}",
            tool,
            arguments,
            text,
            command.arguments,
        )
        return dict(command.arguments)
    return arguments


async def launch_game(params: FunctionCallParams) -> None:
    """Tool handler: launch a catalog game or return to the game menu."""
    context = getattr(params, "context", None)
    requested = player_command(context, guard=False) if context is not None else None
    if requested is not None and requested.tool == "changer_langue":
        await change_language(params)
        return
    language = _language(params)
    arguments = _checked_arguments(params, "lancer_jeu")
    if arguments.get("unclear"):
        await _finish(params, {"ok": False, "message": "Request not understood."}, say(language, "not_understood"))
        return
    if arguments.get("jeu") is None:
        # ASCII on purpose: asked_which_game() finds it even in escaped JSON.
        result = {"ok": False, "message": "Game not understood: Classic, Reborn, Escape or Hunt?"}
        await _finish(params, result, say(language, "game_not_understood"))
        return
    result, spoken = await perform_launch(_bridge(params), arguments.get("jeu"), language=language)
    await _finish(params, result, spoken)


async def set_volume(params: FunctionCallParams) -> None:
    """Tool handler: set, raise, lower or mute the cabinet volume."""
    context = getattr(params, "context", None)
    requested = player_command(context, guard=False) if context is not None else None
    if requested is not None and requested.tool == "changer_langue":
        await change_language(params)
        return
    arguments = _checked_arguments(params, "regler_volume")
    result, spoken = await perform_volume(
        _bridge(params), arguments.get("action"), arguments.get("niveau"), language=_language(params)
    )
    await _finish(params, result, spoken)


async def change_language(params: FunctionCallParams) -> None:
    """The accepted preference is recorded now; success speech belongs to the coordinator."""
    bridge = _bridge(params)
    language = _language(params)
    command = player_command(params.context, guard=False)
    target = command.arguments["language"] if command is not None and command.tool == "changer_langue" else None
    if target is None:
        await _finish(params, {"ok": False, "code": "not-requested"}, say(language, "not_understood"))
        return
    requests = bridge.language_requests if bridge else None
    if requests is None:
        await _finish(params, {"ok": False, "code": "unsupported-capability"}, say(language, "language_unavailable"))
        return
    result, spoken, operation = await requests.request(target)
    try:
        await params.result_callback(result, properties=FunctionCallResultProperties(run_llm=False))
        if spoken is not None:
            await params.llm.push_frame(TTSSpeakFrame(spoken))
    finally:
        requests.settle(operation)


async def rescue_action(llm: Any, context: Any) -> bool:
    """The model answered an action request without a tool: act if the request is clear.

    Returns False when the request is unclear, so the caller says it was not
    understood. The reply is one fixed sentence, never the model's text.
    """
    text = last_player_request(context)
    command = player_command(context, guard=False) if text is not None else None
    if command is None:
        return False
    worker = getattr(llm, "pipeline_worker", None)
    resources = getattr(worker, "app_resources", None)
    bridge = resources if isinstance(resources, ArcadeBridge) else None
    language: LanguageCode = bridge.language if bridge else getattr(llm, "response_language", "fr")
    if command.tool == "changer_langue":
        requests = bridge.language_requests if bridge else None
        if requests is None:
            await llm.push_frame(TTSSpeakFrame(say(language, "language_unavailable")))
        else:
            _, spoken, operation = await requests.request(command.arguments["language"])
            try:
                if spoken is not None:
                    await llm.push_frame(TTSSpeakFrame(spoken))
            finally:
                requests.settle(operation)
        return True
    if command.tool == "preciser":
        spoken = say(language, "which_game")
    elif command.tool == "lancer_jeu":
        _, spoken = await perform_launch(bridge, command.arguments["jeu"], language=language)
    else:
        _, spoken = await perform_volume(
            bridge, command.arguments["action"], command.arguments.get("niveau"), language=language
        )
    logger.info("Rescued arcade request {!r} -> {} {}", text, command.tool, command.arguments)
    await llm.push_frame(TTSSpeakFrame(spoken))
    return True


def arcade_tools(language: LanguageCode = "fr", *, language_requests: bool = False) -> ToolsSchema:
    """Tools advertised to the LLM; handlers are registered with their schemas."""
    return ToolsSchema(
        standard_tools=([
            FunctionSchema(
                name="changer_langue",
                description=("Change the saved cabinet and agent language only on an explicit request."
                             if language == "en" else
                             "Change la langue enregistrée de la borne et de l'agent sur demande explicite."),
                properties={"language": {"type": "string", "enum": ["en", "fr"]}},
                required=["language"], handler=change_language,
            )
        ] if language_requests else []) + [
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
