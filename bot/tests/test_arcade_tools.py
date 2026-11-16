"""Arcade tools: command correlation, timeouts, and argument handling without Unity."""

import asyncio
import unittest
from types import SimpleNamespace
from typing import Any

from pipecat.frames.frames import TTSSpeakFrame

from pixelpilot.arcade_tools import (
    CHEERS,
    COMMAND_TYPE,
    ENGLISH_CHEERS,
    RESULT_TYPE,
    ArcadeBridge,
    arcade_tools,
    launch_game,
    offer_tools,
    set_music_volume,
    set_volume,
    wants_action,
)
from pixelpilot.settings import load_config


class IntentTests(unittest.TestCase):
    def test_action_requests_are_recognized(self):
        for text in (
            "Lance Sea Wolf Hunt.",
            "Je veux jouer à Escape.",
            "Tu peux lancer Reborn ?",
            "Monte le son.",
            "Mets le volume à 30.",
            "Coupe le son.",
            "Retour au menu.",
            "C'est trop fort.",
            "Comment je monte le son ? Monte-le.",
            "Launch Sea Wolf Hunt.",
            "Play Escape.",
            "Set the volume to 40.",
            "Turn the volume down.",
            "Return to the menu.",
            "How do I lower the volume? Lower it, please.",
            "Baisse la musique.",
            "La musique est trop forte.",
            "Réduis le son.",
            "Arrête la musique.",
            "Turn the music down.",
            "Stop the music.",
        ):
            self.assertTrue(wants_action(text), text)

    def test_questions_and_chat_are_not_actions(self):
        for text in (
            "Comment on vise dans Sea Wolf Hunt ?",
            "C'est quoi Sea Wolf Escape ?",
            "Comment je tire dans Sea Wolf Classic ?",
            "Comment je parle avec toi ?",
            "Comment je joue à Hunt ?",
            "Quel est son meilleur score ?",
            "Salut !",
            "How do I play Hunt?",
            "What is the volume set to?",
            "How do I lower the volume?",
            "Turn your head to aim.",
        ):
            self.assertFalse(wants_action(text), text)

    def test_tools_are_offered_only_for_a_new_user_request(self):
        def context(*messages):
            return SimpleNamespace(get_messages=lambda: list(messages))

        user = {"role": "user", "content": "Lance Hunt"}
        tool = {"role": "tool", "content": '{"ok": true}'}
        self.assertTrue(offer_tools(context(user)))
        self.assertFalse(offer_tools(context(user, tool)))
        self.assertFalse(offer_tools(context()))
        parts = {"role": "user", "content": [{"type": "text", "text": "monte le son"}]}
        self.assertTrue(offer_tools(context(parts)))


class FakeRTVI:
    """Record server messages and optionally answer them like the Unity client."""

    def __init__(self, answer: bool = True, ok: bool = True):
        self.sent: list[dict[str, Any]] = []
        self.handlers: dict[str, Any] = {}
        self.answer = answer
        self.ok = ok
        self.message = "fait"

    def event_handler(self, name):
        def register(handler):
            self.handlers[name] = handler
            return handler

        return register

    async def send_server_message(self, data):
        self.sent.append(data)
        if self.answer:
            message = SimpleNamespace(
                type=RESULT_TYPE, data={"id": data["id"], "ok": self.ok, "message": self.message}
            )
            asyncio.get_running_loop().call_soon(
                lambda: asyncio.ensure_future(self.handlers["on_client_message"](self, message))
            )


SPOKEN: list[str] = []


async def call(handler, bridge, *, response_language="fr", **arguments):
    results = []

    async def result_callback(result, properties=None):
        # The confirmation is spoken directly; the LLM must not answer again.
        assert properties is not None and properties.run_llm is False
        results.append(result)

    async def push_frame(frame, *_):
        assert isinstance(frame, TTSSpeakFrame)
        SPOKEN.append(frame.text)

    params = SimpleNamespace(
        arguments=arguments,
        app_resources=bridge,
        result_callback=result_callback,
        llm=SimpleNamespace(push_frame=push_frame, response_language=response_language),
    )
    await handler(params)
    return results[0]


class BridgeTests(unittest.IsolatedAsyncioTestCase):
    async def test_result_comes_from_the_correlated_client_answer(self):
        rtvi = FakeRTVI(ok=False)
        bridge = ArcadeBridge(1.0)
        bridge.attach(rtvi)
        result = await bridge.send("open_menu")
        self.assertEqual(result, {"ok": False, "message": "fait"})
        self.assertEqual(rtvi.sent[0]["t"], COMMAND_TYPE)
        self.assertEqual(rtvi.sent[0]["action"], "open_menu")

    async def test_silent_cabinet_times_out_as_failure(self):
        bridge = ArcadeBridge(0.05)
        bridge.attach(FakeRTVI(answer=False))
        result = await bridge.send("open_menu")
        self.assertFalse(result["ok"])

    async def test_unattached_bridge_reports_disconnection(self):
        result = await ArcadeBridge(1.0).send("open_menu")
        self.assertFalse(result["ok"])

    async def test_foreign_and_stale_results_are_ignored(self):
        bridge = ArcadeBridge(1.0)
        bridge.resolve({"id": "unknown", "ok": True})
        bridge.resolve("not a dict")
        bridge.resolve(None)


class ToolHandlerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.rtvi = FakeRTVI()
        self.bridge = ArcadeBridge(1.0)
        self.bridge.attach(self.rtvi)

    async def test_game_values_map_to_catalog_titles(self):
        result = await call(launch_game, self.bridge, jeu="sea_wolf_hunt")
        self.assertTrue(result["ok"])
        self.assertEqual(self.rtvi.sent[-1]["action"], "launch_game")
        self.assertEqual(self.rtvi.sent[-1]["game"], "Sea Wolf Hunt")

    async def test_menu_returns_to_game_selection(self):
        await call(launch_game, self.bridge, jeu="menu")
        self.assertEqual(self.rtvi.sent[-1]["action"], "open_menu")

    async def test_unknown_game_is_not_sent(self):
        result = await call(launch_game, self.bridge, jeu="pacman")
        self.assertFalse(result["ok"])
        self.assertEqual(self.rtvi.sent, [])

    async def test_volume_level_accepts_model_formats_and_is_clamped(self):
        for value, expected in ((40, 40), ("55", 55), ("70%", 70), (42.6, 43), (150, 100), (-5, 0)):
            await call(set_volume, self.bridge, action="regler", niveau=value)
            self.assertEqual(self.rtvi.sent[-1]["level"], expected)
            self.assertEqual(self.rtvi.sent[-1]["mode"], "set")

    async def test_nonfinite_volume_levels_are_rejected_without_a_command(self):
        for value in (float("inf"), float("-inf"), float("nan"), "1e10000"):
            with self.subTest(value=value):
                result = await call(set_volume, self.bridge, action="regler", niveau=value)
                self.assertFalse(result["ok"])
        self.assertEqual(self.rtvi.sent, [])

    async def test_set_without_level_and_unknown_action_are_rejected(self):
        self.assertFalse((await call(set_volume, self.bridge, action="regler"))["ok"])
        self.assertFalse((await call(set_volume, self.bridge, action="exploser"))["ok"])
        self.assertEqual(self.rtvi.sent, [])

    async def test_relative_and_mute_modes(self):
        await call(set_volume, self.bridge, action="monter")
        self.assertEqual(self.rtvi.sent[-1], {**self.rtvi.sent[-1], "mode": "up"})
        self.assertNotIn("level", self.rtvi.sent[-1])
        await call(set_volume, self.bridge, action="couper", niveau=30)
        self.assertEqual(self.rtvi.sent[-1]["mode"], "mute")
        self.assertNotIn("level", self.rtvi.sent[-1])

    async def test_music_tool_sends_its_own_action(self):
        await call(set_music_volume, self.bridge, action="baisser", niveau=10)
        self.assertEqual(self.rtvi.sent[-1]["action"], "set_music_volume")
        self.assertEqual(self.rtvi.sent[-1]["mode"], "down")
        self.assertEqual(self.rtvi.sent[-1]["level"], 10)
        await call(set_music_volume, self.bridge, action="couper", niveau=30)
        self.assertEqual(self.rtvi.sent[-1]["mode"], "mute")
        self.assertNotIn("level", self.rtvi.sent[-1])
        await call(set_volume, self.bridge, action="monter")
        self.assertEqual(self.rtvi.sent[-1]["action"], "set_volume")

    async def test_music_validation_matches_the_general_volume(self):
        self.assertFalse((await call(set_music_volume, self.bridge, action="regler"))["ok"])
        self.assertFalse((await call(set_music_volume, self.bridge, action="exploser"))["ok"])
        self.assertEqual(self.rtvi.sent, [])

    async def test_music_confirmations_use_the_reported_state(self):
        SPOKEN.clear()
        self.rtvi.message = "Musique réglée à 40 %."
        await call(set_music_volume, self.bridge, action="regler", niveau=40)
        self.rtvi.message = "Musique coupée (volume à 0 %)."
        await call(set_music_volume, self.bridge, action="couper")
        self.rtvi.message = "Son coupé (volume à 0 %)."
        await call(set_volume, self.bridge, action="couper")
        self.rtvi.message = "fait"
        await call(set_music_volume, self.bridge, action="monter")
        self.assertEqual(
            SPOKEN,
            [
                "D'accord. Musique réglée à 40 pour cent.",
                "D'accord. La musique est coupée.",
                "D'accord. Le son est coupé.",
                "Le volume de la musique a été modifié.",
            ],
        )

    async def test_cabinet_without_music_volume_reports_a_failure(self):
        SPOKEN.clear()
        self.rtvi.ok = False
        self.rtvi.message = "Action inconnue : set_music_volume"
        result = await call(set_music_volume, self.bridge, action="baisser")
        self.assertFalse(result["ok"])
        self.assertEqual(SPOKEN, ["Désolé, ça n'a pas marché."])

    async def test_missing_bridge_fails_without_raising(self):
        result = await call(launch_game, None, jeu="sea_wolf_classic")
        self.assertFalse(result["ok"])

    async def test_confirmations_are_one_short_sentence(self):
        SPOKEN.clear()
        await call(launch_game, self.bridge, jeu="sea_wolf_reborn")
        await call(launch_game, self.bridge, jeu="menu")
        self.rtvi.message = "Volume réglé à 60 %."
        await call(set_volume, self.bridge, action="regler", niveau=60)
        launch, *others = SPOKEN
        cheer = launch.removeprefix("D'accord, je lance Sea Wolf Reborn. ")
        self.assertIn(cheer, CHEERS["sea_wolf_reborn"])
        self.assertEqual(
            others,
            ["D'accord, je retourne au menu.", "D'accord. Volume réglé à 60 pour cent."],
        )

    async def test_failures_and_no_ops_say_what_happened(self):
        SPOKEN.clear()
        self.rtvi.message = "Sea Wolf Hunt est déjà lancé."
        await call(launch_game, self.bridge, jeu="sea_wolf_hunt")
        await call(launch_game, None, jeu="sea_wolf_hunt")
        self.assertEqual(
            SPOKEN,
            [
                "Sea Wolf Hunt est déjà lancé.",
                "Désolé, ça n'a pas marché. La borne n'est pas connectée.",
            ],
        )


class SchemaTests(unittest.TestCase):
    def test_tools_carry_their_handlers(self):
        tools = {tool.name: tool for tool in arcade_tools().standard_tools}
        self.assertEqual(set(tools), {"lancer_jeu", "regler_volume", "regler_musique"})
        self.assertIs(tools["lancer_jeu"].handler, launch_game)
        self.assertIs(tools["regler_volume"].handler, set_volume)
        self.assertIs(tools["regler_musique"].handler, set_music_volume)
        self.assertEqual(tools["regler_musique"].properties, tools["regler_volume"].properties)
        self.assertIn("musique", tools["regler_musique"].description)

    def test_tools_are_opt_in_for_local_audio(self):
        self.assertTrue(load_config()["arcade"]["tools_enabled"])

    def test_english_descriptions_keep_wire_identifiers(self):
        tools = {tool.name: tool for tool in arcade_tools("en").standard_tools}
        self.assertIn("Launch", tools["lancer_jeu"].description)
        self.assertIn("Change", tools["regler_volume"].description)
        self.assertEqual(tools["lancer_jeu"].required, ["jeu"])
        self.assertIn("couper", tools["regler_volume"].properties["action"]["enum"])


class EnglishToolTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        SPOKEN.clear()
        self.rtvi = FakeRTVI()
        self.bridge = ArcadeBridge(0.05, language="en")
        self.bridge.attach(self.rtvi)

    async def test_launch_menu_and_legacy_volume_are_english(self):
        await call(launch_game, self.bridge, jeu="sea_wolf_hunt")
        await call(launch_game, self.bridge, jeu="menu")
        self.rtvi.message = "Volume réglé à 60 %."
        await call(set_volume, self.bridge, action="regler", niveau=60)
        cheer = SPOKEN[0].removeprefix("Okay, I'm launching Sea Wolf Hunt. ")
        self.assertIn(cheer, ENGLISH_CHEERS["sea_wolf_hunt"])
        self.assertEqual(
            SPOKEN[1:],
            ["Okay, I'm returning to the menu.", "The volume is set to 60 percent."],
        )
        self.assertEqual(self.rtvi.sent[-1]["level"], 60)

    async def test_known_no_op_and_unknown_text_are_not_read_in_french(self):
        self.rtvi.message = "Sea Wolf Hunt est déjà lancé."
        await call(launch_game, self.bridge, jeu="sea_wolf_hunt")
        self.rtvi.message = "Texte arbitraire de la borne."
        await call(set_volume, self.bridge, action="monter")
        await call(launch_game, self.bridge, jeu="menu")
        self.rtvi.ok = False
        await call(launch_game, self.bridge, jeu="menu")
        self.assertEqual(
            SPOKEN,
            [
                "Sea Wolf Hunt is already running.",
                "The volume has been updated.",
                "Done.",
                "Sorry, that didn't work.",
            ],
        )

    async def test_validation_missing_bridge_and_timeout_are_english(self):
        await call(launch_game, None, response_language="en", jeu="sea_wolf_hunt")
        await call(launch_game, self.bridge, jeu="unknown")
        await call(set_volume, self.bridge, action="regler")
        self.rtvi.answer = False
        await call(launch_game, self.bridge, jeu="menu")
        self.assertEqual(
            SPOKEN,
            [
                "Sorry, that didn't work. The cabinet is not connected.",
                "Sorry, that didn't work. I don't know that game.",
                "Sorry, that didn't work. Please specify a volume between zero and one hundred.",
                "Sorry, that didn't work. The cabinet did not respond in time.",
            ],
        )

    async def test_volume_confirmation_uses_reported_state_not_requested_value(self):
        self.rtvi.message = "Volume réglé à 35 %."
        await call(set_volume, self.bridge, action="regler", niveau=40)
        self.assertEqual(SPOKEN, ["The volume is set to 35 percent."])

    async def test_music_confirmations_are_english(self):
        self.rtvi.message = "Musique réglée à 30 %."
        await call(set_music_volume, self.bridge, action="regler", niveau=30)
        self.rtvi.message = "Texte arbitraire de la borne."
        await call(set_music_volume, self.bridge, action="baisser")
        self.assertEqual(
            SPOKEN, ["The music volume is set to 30 percent.", "The music volume has been updated."]
        )


if __name__ == "__main__":
    unittest.main()
