"""Stable game IDs and titles shared with the SeaWolf Unity client."""

from typing import Literal

GameId = Literal["sea_wolf_classic", "sea_wolf_reborn", "sea_wolf_escape", "sea_wolf_hunt"]

# Tool value -> title in the Unity game catalog (GameEntry.gameTitle).
GAME_TITLES = {
    "sea_wolf_classic": "Sea Wolf Classic",
    "sea_wolf_reborn": "Sea Wolf Reborn",
    "sea_wolf_escape": "Sea Wolf Escape",
    "sea_wolf_hunt": "Sea Wolf Hunt",
}
