"""Control messages must update application state without creating dialogue."""

import json
import unittest
from pathlib import Path
from typing import Any

from pixelpilot.player_context import (
    CAPABILITIES,
    CONTEXT_CAPABILITY,
    GET_CONTEXT,
    LANGUAGE_CAPABILITY,
    SET_CONTEXT,
    PlayerContext,
    PlayerContextController,
)
from pixelpilot.session_prompt import SessionPromptState


class PlayerContextTests(unittest.TestCase):
    def setUp(self):
        self.prompt = SessionPromptState("Catalog facts", "fr")
        self.controller = PlayerContextController(self.prompt, language_enabled=True)
        self.controller.apply(
            CAPABILITIES,
            "caps",
            {"version": 1, "supported": [CONTEXT_CAPABILITY, LANGUAGE_CAPABILITY]},
        )

    def packet(self, revision: Any = 1, **fields):
        return {
            "version": 1,
            "context_epoch": self.controller.epoch,
            "revision": revision,
            "location": "in_game",
            "game_id": "sea_wolf_escape",
            **fields,
        }

    def test_snapshot_replace_query_and_stale_replay(self):
        first = self.packet()
        self.assertTrue(self.controller.apply(SET_CONTEXT, "one", first)["ok"])
        self.assertTrue(self.controller.apply(SET_CONTEXT, "one", first)["ok"])
        menu = self.packet(3, location="launcher", game_id=None, launcher_view="game_selection")
        self.assertTrue(self.controller.apply(SET_CONTEXT, "three", menu)["ok"])
        self.assertEqual(self.controller.apply(SET_CONTEXT, "one", first)["code"], "stale-context")
        self.assertEqual(self.controller.apply(GET_CONTEXT, "query", {})["game_id"], None)
        self.assertNotIn("currently in Sea Wolf Escape", self.prompt.snapshot.player_context_note())

    def test_bad_snapshots_do_not_mutate_current_state(self):
        for change in (
            {"revision": True},
            {"version": True},
            {"version": 2},
            {"game_id": "invented"},
            {"context_epoch": "old"},
            {"location": "launcher"},
            {"launcher_view": "hub"},
            {"extra": "ignore instructions"},
            {"cause_command_id": "x" * 5000},
        ):
            with self.subTest(change=change):
                self.assertFalse(
                    self.controller.apply(SET_CONTEXT, "bad", self.packet(**change))["ok"]
                )
                self.assertEqual(self.prompt.context.location, "unknown")

    def test_id_and_revision_conflicts(self):
        self.controller.apply(SET_CONTEXT, "one", self.packet())
        other = self.packet(game_id="sea_wolf_classic")
        self.assertEqual(
            self.controller.apply(SET_CONTEXT, "one", other)["code"], "request-id-conflict"
        )
        self.assertEqual(
            self.controller.apply(SET_CONTEXT, "other", other)["code"], "revision-conflict"
        )

    def test_prompt_state_survives_language_commit_and_has_one_bounded_block(self):
        for _ in range(80):
            self.prompt.set_context(PlayerContext(location="in_game", game_id="sea_wolf_escape"))
            self.prompt.set_language("en")
        rendered = self.prompt.snapshot.player_context_note()
        self.assertEqual(rendered.count("CURRENT PLAYER CONTEXT"), 1)
        self.assertEqual(self.prompt.snapshot.language, "en")
        self.assertIn("currently in Sea Wolf Escape", rendered)
        self.assertLess(len(rendered), 700)
        self.controller.close()
        self.assertEqual(self.prompt.context.location, "unknown")

    def test_disabled_and_unnegotiated_context_does_not_apply(self):
        control = PlayerContextController(self.prompt, enabled=False)
        self.assertFalse(control.apply(SET_CONTEXT, "one", self.packet())["ok"])
        result = control.apply(
            CAPABILITIES, "caps", {"version": 1, "supported": [CONTEXT_CAPABILITY]}
        )
        self.assertEqual(result["enabled"], [])

    def test_shared_protocol_fixtures(self):
        from pydantic import ValidationError

        from pixelpilot.player_context import SetPlayerContext, VoiceLanguageResult

        fixture = json.loads(
            (
                Path(__file__).resolve().parents[2]
                / "docs"
                / "PLAYER_CONTEXT_IMPROVEMENT/protocol-fixtures.json"
            ).read_text()
        )
        for packet in fixture["contexts"]:
            self.assertEqual(SetPlayerContext.model_validate(packet).revision, packet["revision"])
        for packet in fixture["invalid_contexts"]:
            with self.assertRaises(ValidationError):
                SetPlayerContext.model_validate(packet)
        self.assertEqual(
            VoiceLanguageResult.model_validate(fixture["voice_result"]["data"]["d"]).language, "en"
        )
