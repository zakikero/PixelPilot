"""Resolve immutable language profile snapshots without loading models."""

import os
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Literal, cast

LanguageCode = Literal["en", "fr"]


@dataclass(frozen=True)
class SessionLanguage:
    code: LanguageCode
    source: str
    tts_voice: str
    tts_language: str
    stt_initial_prompt: str | None


def resolve_language(
    config: dict[str, Any],
    body: Any = None,
    *,
    environment: Mapping[str, str] | None = None,
) -> SessionLanguage:
    """Client preference wins over the server override and configured default."""
    environment = os.environ if environment is None else environment
    if body is not None and not isinstance(body, dict):
        raise ValueError("request_data must be an object with an optional language: en or fr")
    if body is not None and "language" in body:
        code = body["language"]
        source = "client"
    elif "PIXELPILOT_LANGUAGE" in environment:
        code = environment["PIXELPILOT_LANGUAGE"]
        source = "server override (--language/PIXELPILOT_LANGUAGE)"
    else:
        code = config["language"]["default"]
        source = "configuration"
    if not isinstance(code, str) or code not in ("en", "fr"):
        raise ValueError(f"Invalid language from {source}: expected 'en' or 'fr'")
    profile = config["language"]["profiles"][code]
    return SessionLanguage(
        code=cast(LanguageCode, code),
        source=source,
        tts_voice=profile["tts_voice"],
        tts_language=profile["tts_language"],
        stt_initial_prompt=profile["stt_initial_prompt"],
    )


def configure_session(config: dict[str, Any], body: Any = None) -> dict[str, Any]:
    """Do not mutate the server configuration or share session language state."""
    selected = resolve_language(config, body)
    effective = deepcopy(config)
    effective["session_language"] = selected
    return effective


def session_language(config: dict[str, Any]) -> SessionLanguage:
    """Direct pipeline callers use the same defaults as the CLI."""
    return config.get("session_language") or resolve_language(config)


MESSAGES = {
    "en": {
        "language_choice": "Please choose English or French.",
        "language_unavailable": "This connection cannot change the cabinet language. Please use Settings.",
        "language_busy": "A language change is already pending.",
        "language_applied": "I now speak English.",
        "language_failed": "The language setting was accepted, but speech could not be synchronized.",
        "not_understood": "Sorry, I didn't understand.",
        "which_game": "Which one: Classic, Reborn, Escape or Hunt?",
        "game_not_understood": "Sorry, I didn't understand which game. Choose Classic, Reborn, Escape or Hunt.",
        "offer": "I can explain a game or launch one for you.",
        "game_missing_build": "{game} is unavailable in this build.",
        "disconnected": "The cabinet is not connected.",
        "timeout": "The cabinet did not respond in time.",
        "unknown_game": "I don't know that game.",
        "unknown_volume": "That volume setting is not supported.",
        "missing_level": "Please specify a volume between zero and one hundred.",
        "failed": "Sorry, that didn't work.",
        "done": "Done.",
        "launch": "Okay, I'm launching {game}.",
        "menu": "Okay, I'm returning to the menu.",
        "already_game": "{game} is already running.",
        "already_menu": "You are already in the menu.",
        "volume": "The volume is set to {level} percent.",
        "muted": "The sound is muted.",
        "volume_changed": "The volume has been updated.",
        "music_volume": "The music volume is set to {level} percent.",
        "music_muted": "The music is muted.",
        "music_volume_changed": "The music volume has been updated.",
    },
    "fr": {
        "language_choice": "Choisis le français ou l'anglais.",
        "language_unavailable": "Cette connexion ne peut pas changer la langue de la borne. Utilise les paramètres.",
        "language_busy": "Un changement de langue est déjà en cours.",
        "language_applied": "Je parle maintenant français.",
        "language_failed": "La langue a été acceptée, mais la voix n'a pas pu être synchronisée.",
        "not_understood": "Désolé, je n'ai pas compris.",
        "which_game": "Lequel : Classic, Reborn, Escape ou Hunt ?",
        "game_not_understood": "Désolé, je n'ai pas compris quel jeu. Tu as le choix entre Classic, Reborn, Escape et Hunt.",
        "offer": "Je peux t'expliquer un jeu ou le lancer pour toi.",
        "game_missing_build": "{game} est introuvable dans ce build.",
        "disconnected": "La borne n'est pas connectée.",
        "timeout": "La borne n'a pas répondu à temps.",
        "unknown_game": "Je ne connais pas ce jeu.",
        "unknown_volume": "Réglage du volume inconnu.",
        "missing_level": "Il faut un niveau entre 0 et 100.",
        "failed": "Désolé, ça n'a pas marché.",
        "done": "D'accord, c'est fait.",
        "launch": "D'accord, je lance {game}.",
        "menu": "D'accord, je retourne au menu.",
        "already_game": "{game} est déjà lancé.",
        "already_menu": "Tu es déjà dans le menu.",
        "volume": "Volume réglé à {level} pour cent.",
        "muted": "Le son est coupé.",
        "volume_changed": "Le volume a été modifié.",
        "music_volume": "Musique réglée à {level} pour cent.",
        "music_muted": "La musique est coupée.",
        "music_volume_changed": "Le volume de la musique a été modifié.",
    },
}


def say(language: LanguageCode, key: str, **values: Any) -> str:
    return MESSAGES[language][key].format(**values)
