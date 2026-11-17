"""One bounded current-state block, rendered from a snapshot per LLM request."""

from dataclasses import dataclass, replace

from .localization import LanguageCode
from .player_context import PlayerContext

GAME_TITLES = {
    "sea_wolf_classic": "Sea Wolf Classic", "sea_wolf_reborn": "Sea Wolf Reborn",
    "sea_wolf_escape": "Sea Wolf Escape", "sea_wolf_hunt": "Sea Wolf Hunt",
}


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
            current = f"The user is currently in {title} ({context.game_id})."
        elif context.location == "launcher":
            current = f"The user is in the launcher ({context.launcher_view}). No game is active."
        elif context.location == "transitioning":
            target = GAME_TITLES.get(context.target_game_id or "", "another location")
            current = f"The user is transitioning to {target}. Entry is pending."
        else:
            current = "The user's current location/game is unknown."
        return f"CURRENT PLAYER CONTEXT\n{current}"


class SessionPromptState:
    def __init__(self, knowledge: str, language: LanguageCode):
        self.knowledge = knowledge
        self.snapshot = PromptSnapshot(language, PlayerContext())

    @property
    def context(self):
        return self.snapshot.context

    def set_context(self, context: PlayerContext, *, revision: int | None = None):
        self.snapshot = replace(self.snapshot, context=context, revision=revision)

    def set_language(self, language: LanguageCode):
        # Merge onto the latest state: a game update may have arrived during drain.
        self.snapshot = replace(self.snapshot, language=language)
