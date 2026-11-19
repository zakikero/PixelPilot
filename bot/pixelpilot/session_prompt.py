"""Connection-scoped language and scene snapshots for Ollama requests."""

from dataclasses import dataclass, replace

from .game_catalog import GAME_TITLES
from .localization import LanguageCode
from .player_context import PlayerContext


@dataclass(frozen=True)
class PromptSnapshot:
    language: LanguageCode
    context: PlayerContext
    revision: int | None = None

    def player_context_note(self) -> str:
        context = self.context
        if context.location == "in_game":
            assert context.game_id is not None
            title = GAME_TITLES[context.game_id]
            if self.language == "fr":
                current = (
                    f"Jeu actuel confirmé : {title} ({context.game_id}). "
                    "Pour une question de jeu sans autre titre dans le dernier message, "
                    f"utilise la fiche de {title}."
                )
            else:
                current = (
                    f"The user is currently in {title} ({context.game_id}). "
                    "If the latest gameplay question or request for advice has no game title, "
                    f"answer about {title}."
                )
        elif context.location == "launcher":
            current = f"The user is in the launcher ({context.launcher_view}). No game is active."
        elif context.location == "transitioning":
            target = (
                GAME_TITLES[context.target_game_id]
                if context.target_game_id
                else "another location"
            )
            current = (
                f"The player is on the way to {target}. Entry is pending. "
                "If asked where they are or whether they have entered, report the transition."
            )
        else:
            current = "Location unknown. Unity has yet to report a game or launcher location."
        live_status = (
            "Données de manche : indisponibles."
            if self.language == "fr"
            else ("Live gameplay data: unavailable.")
        )
        return f"CURRENT PLAYER CONTEXT\n{current}\n{live_status}"


class SessionPromptState:
    def __init__(self, knowledge: str, language: LanguageCode) -> None:
        self.knowledge = knowledge
        self.snapshot = PromptSnapshot(language, PlayerContext())

    @property
    def context(self) -> PlayerContext:
        return self.snapshot.context

    def set_context(self, context: PlayerContext, *, revision: int | None = None) -> None:
        self.snapshot = replace(self.snapshot, context=context, revision=revision)

    def set_language(self, language: LanguageCode) -> None:
        # Merge onto the latest state: a game update may have arrived during drain.
        self.snapshot = replace(self.snapshot, language=language)
