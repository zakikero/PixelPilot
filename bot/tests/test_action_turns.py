"""Action requests: the LLM decides; a parser rescues and corrects it, and it never chats."""

import unittest
from types import SimpleNamespace
from typing import Literal
from unittest.mock import Mock, patch

from pipecat.frames.frames import FunctionCallsStartedFrame, LLMTextFrame, TTSSpeakFrame
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.services.llm_service import FunctionCallParams, LLMService
from pipecat.services.ollama.llm import OLLamaLLMService
from test_arcade_tools import FakeRTVI

from pixelpilot.arcade_tools import (
    GAMES,
    ArcadeBridge,
    ArcadeCommand,
    _checked_arguments,
    arcade_tools,
    claims_action,
    launch_game,
    offer_tools,
    player_command,
    rescue_action,
    resolve_command,
    set_music_volume,
    set_volume,
)
from pixelpilot.localization import say
from pixelpilot.services import BoundedOllamaLLMService


class ResolveCommandTests(unittest.TestCase):
    def test_clear_game_requests(self):
        cases = {
            "Lance Sea Wolf Hunt.": "sea_wolf_hunt",
            "Je veux jouer à Escape.": "sea_wolf_escape",
            "Tu peux lancer Reborn ?": "sea_wolf_reborn",
            "Lance C Wolf Rebourne": "sea_wolf_reborn",
            "Démarre le classique": "sea_wolf_classic",
            "Launch Sea Wolf Classic": "sea_wolf_classic",
            "Ouvre Seawolf Heunt": "sea_wolf_hunt",
            "Non, j'ai dit Sea Wolf Classic.": "sea_wolf_classic",
            "Non, plutôt Escape": "sea_wolf_escape",
            "Retour au menu.": "menu",
            "Quitte le jeu": "menu",
        }
        for text, game in cases.items():
            with self.subTest(text=text):
                self.assertEqual(resolve_command(text), ArcadeCommand("lancer_jeu", {"jeu": game}))

    def test_clear_volume_requests(self):
        cases = {
            "Monte le son.": {"action": "monter"},
            "Monte le son de 10": {"action": "monter", "niveau": 10},
            "C'est trop fort.": {"action": "baisser"},
            "Mets le volume à 30.": {"action": "regler", "niveau": 30},
            "Mets le volume à 45 %": {"action": "regler", "niveau": 45},
            "Coupe le son.": {"action": "couper"},
        }
        for text, arguments in cases.items():
            with self.subTest(text=text):
                self.assertEqual(resolve_command(text), ArcadeCommand("regler_volume", arguments))

    def test_general_volume_synonyms(self):
        cases = {
            "Baisse le son.": {"action": "baisser"},
            "Moins fort s'il te plaît.": {"action": "baisser"},
            "C'est trop bruyant.": {"action": "baisser"},
            "Réduis le volume.": {"action": "baisser"},
            "Remonte le volume.": {"action": "monter"},
            "Plus fort !": {"action": "monter"},
            "Arrête le son.": {"action": "couper"},
            "Lower the volume.": {"action": "baisser"},
            "Turn the sound up.": {"action": "monter"},
        }
        for text, arguments in cases.items():
            with self.subTest(text=text):
                self.assertEqual(resolve_command(text), ArcadeCommand("regler_volume", arguments))

    def test_clear_music_requests(self):
        cases = {
            "Baisse la musique.": {"action": "baisser"},
            "La musique est trop forte.": {"action": "baisser"},
            "Baisse le volume de la musique de 10.": {"action": "baisser", "niveau": 10},
            "Monte la musique.": {"action": "monter"},
            "Mets la musique à 30 %.": {"action": "regler", "niveau": 30},
            "Coupe la musique.": {"action": "couper"},
            "Arrête la musique.": {"action": "couper"},
            "Turn the music down.": {"action": "baisser"},
            "Mute the music.": {"action": "couper"},
        }
        for text, arguments in cases.items():
            with self.subTest(text=text):
                self.assertEqual(resolve_command(text), ArcadeCommand("regler_musique", arguments))

    def test_a_target_level_sets_it_even_after_a_direction(self):
        cases = {
            "Baisse le son de la musique à 3%.": (
                "regler_musique",
                {"action": "regler", "niveau": 3},
            ),
            "Montre la musique à 100% !": ("regler_musique", {"action": "regler", "niveau": 100}),
            "Monte le son à 80": ("regler_volume", {"action": "regler", "niveau": 80}),
            "Turn the music down to 20": ("regler_musique", {"action": "regler", "niveau": 20}),
            "Monte la musique de 10": ("regler_musique", {"action": "monter", "niveau": 10}),
        }
        for text, (tool, arguments) in cases.items():
            with self.subTest(text=text):
                self.assertEqual(resolve_command(text), ArcadeCommand(tool, arguments))

    def test_misheard_and_indirect_music_requests(self):
        for text in (
            "Montre la musique.",
            "Montre le son de la musique.",
            "Je n'entends pas la musique.",
        ):
            with self.subTest(text=text):
                self.assertEqual(
                    resolve_command(text), ArcadeCommand("regler_musique", {"action": "monter"})
                )
        self.assertIsNone(resolve_command("Montre-moi les contrôles de Hunt"))

    def test_music_and_general_volume_together_are_not_guessed(self):
        for text in (
            "Baisse la musique et le volume général",
            "Monte la musique de Hunt",
            "Arrête de parler",
        ):
            with self.subTest(text=text):
                self.assertIsNone(resolve_command(text))

    def test_random_game_is_picked_and_marked(self):
        for text in (
            "Lance un jeu au hasard",
            "Lance n'importe quel jeu",
            "Choisis un jeu et lance-le",
        ):
            with self.subTest(text=text):
                command = resolve_command(text)
                assert command is not None
                self.assertEqual(command.tool, "lancer_jeu")
                self.assertIn(command.arguments["jeu"], GAMES)
                self.assertTrue(command.picked)

    def test_an_unnamed_sea_wolf_asks_which_one(self):
        self.assertEqual(resolve_command("Lance Sea Wolf"), ArcadeCommand("preciser", {}))

    def test_questions_and_unclear_requests_are_not_guessed(self):
        for text in (
            "Comment on vise dans Sea Wolf Hunt ?",
            "C'est quoi Sea Wolf Escape ?",
            "Comment je joue à Hunt ?",
            "Salut !",
            "Lance Hunt et monte le son",
            "Lance Hunt ou Escape",
            "Mets-moi un truc",
            "Lance le jeu avec les poissons",
            "Monte",
        ):
            with self.subTest(text=text):
                self.assertIsNone(resolve_command(text))


def context(text: str) -> LLMContext:
    return LLMContext(messages=[{"role": "user", "content": text}], tools=arcade_tools())


class Cabinet:
    def __init__(self):
        self.rtvi = FakeRTVI()
        self.bridge = ArcadeBridge(1.0)
        self.bridge.attach(self.rtvi)
        self.spoken: list[str] = []


class RescueTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.cabinet = Cabinet()

        async def push_frame(frame, *_):
            assert isinstance(frame, TTSSpeakFrame)
            self.cabinet.spoken.append(frame.text)

        self.llm = SimpleNamespace(
            pipeline_worker=SimpleNamespace(app_resources=self.cabinet.bridge),
            push_frame=push_frame,
        )

    async def test_clear_launch_is_rescued_with_one_sentence(self):
        self.assertTrue(await rescue_action(self.llm, context("Lance Sea Wolf Hunt")))
        self.assertEqual(self.cabinet.rtvi.sent[-1]["game"], "Sea Wolf Hunt")
        self.assertEqual(len(self.cabinet.spoken), 1)
        self.assertTrue(self.cabinet.spoken[0].startswith("D'accord, je lance Sea Wolf Hunt. "))

    async def test_random_request_is_rescued(self):
        self.assertTrue(await rescue_action(self.llm, context("Lance un jeu au hasard")))
        self.assertIn(self.cabinet.rtvi.sent[-1]["game"], GAMES.values())

    async def test_failed_launch_says_so(self):
        self.cabinet.rtvi.ok = False
        self.cabinet.rtvi.message = "Sea Wolf Hunt est introuvable dans ce build."
        await rescue_action(self.llm, context("Lance Sea Wolf Hunt"))
        self.assertEqual(
            self.cabinet.spoken,
            ["Désolé, ça n'a pas marché. Sea Wolf Hunt est introuvable dans ce build."],
        )

    async def test_ambiguous_game_is_clarified_without_a_command(self):
        self.assertTrue(await rescue_action(self.llm, context("Lance Sea Wolf")))
        self.assertEqual(self.cabinet.rtvi.sent, [])
        self.assertEqual(self.cabinet.spoken, [say("fr", "which_game")])

    async def test_music_request_is_rescued_on_the_music_volume(self):
        self.cabinet.rtvi.message = "Musique réglée à 60 %."
        self.assertTrue(await rescue_action(self.llm, context("Baisse la musique")))
        self.assertEqual(self.cabinet.rtvi.sent[-1]["action"], "set_music_volume")
        self.assertEqual(self.cabinet.rtvi.sent[-1]["mode"], "down")
        self.assertEqual(self.cabinet.spoken, ["D'accord. Musique réglée à 60 pour cent."])

    async def test_a_bare_level_follows_the_previous_music_change(self):
        ctx = LLMContext(
            messages=[
                {"role": "user", "content": "Coupe la musique"},
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "1",
                            "type": "function",
                            "function": {
                                "name": "regler_musique",
                                "arguments": '{"action": "couper"}',
                            },
                        }
                    ],
                },
                {"role": "tool", "tool_call_id": "1", "content": '{"ok": true}'},
                {"role": "user", "content": "A 30% !"},
            ],
            tools=arcade_tools(),
        )
        self.assertTrue(offer_tools(ctx))
        self.assertTrue(await rescue_action(self.llm, ctx))
        self.assertEqual(self.cabinet.rtvi.sent[-1]["action"], "set_music_volume")
        self.assertEqual(self.cabinet.rtvi.sent[-1]["mode"], "set")
        self.assertEqual(self.cabinet.rtvi.sent[-1]["level"], 30)

    async def test_monte_a_100_after_a_spoken_music_confirmation_targets_the_music(self):
        ctx = LLMContext(
            messages=[
                {"role": "user", "content": "Je mets la musique à 10%"},
                {"role": "assistant", "content": "D'accord. Musique réglée à 10 pour cent."},
                {"role": "user", "content": "Monte à 100%."},
            ],
            tools=arcade_tools(),
        )
        self.assertEqual(
            player_command(ctx),
            ArcadeCommand("regler_musique", {"action": "regler", "niveau": 100}),
        )

    async def test_a_bare_level_without_a_previous_volume_change_is_not_guessed(self):
        self.assertIsNone(player_command(context("A 30% !")))

    async def test_unclear_request_is_not_rescued(self):
        self.assertFalse(await rescue_action(self.llm, context("Mets-moi un truc")))
        self.assertEqual(self.cabinet.rtvi.sent, [])


class ModelToolCallTests(unittest.IsolatedAsyncioTestCase):
    """The model's own tool calls run, except where they contradict the player's clear words."""

    async def asyncSetUp(self):
        self.cabinet = Cabinet()

    async def call(self, handler, said: str, **arguments):
        async def result_callback(result, properties=None):
            pass

        async def push_frame(frame, *_):
            self.cabinet.spoken.append(frame.text)

        ctx = context(said)
        ctx.add_message({"role": "assistant", "content": "", "tool_calls": []})
        params = SimpleNamespace(
            arguments=arguments,
            app_resources=self.cabinet.bridge,
            context=ctx,
            result_callback=result_callback,
            llm=SimpleNamespace(push_frame=push_frame),
        )
        await handler(params)
        return self.cabinet.rtvi.sent[-1] if self.cabinet.rtvi.sent else None

    async def test_model_can_pick_a_game_for_an_open_request(self):
        sent = await self.call(launch_game, "Lance-moi un jeu au hasard", jeu="sea_wolf_escape")
        assert sent is not None
        self.assertEqual(sent["game"], "Sea Wolf Escape")

    async def test_model_choice_stands_when_the_parser_has_no_opinion(self):
        sent = await self.call(launch_game, "Lance le jeu avec les poissons", jeu="sea_wolf_hunt")
        assert sent is not None
        self.assertEqual(sent["game"], "Sea Wolf Hunt")

    async def test_player_named_game_overrides_a_wrong_model_choice(self):
        sent = await self.call(launch_game, "Lance Sea Wolf Hunt", jeu="sea_wolf_escape")
        assert sent is not None
        self.assertEqual(sent["game"], "Sea Wolf Hunt")

    async def test_player_volume_overrides_a_wrong_model_level(self):
        sent = await self.call(set_volume, "Mets le volume à 30", action="regler", niveau=80)
        assert sent is not None
        self.assertEqual(sent["level"], 30)

    async def test_music_request_overrides_a_general_volume_tool_call(self):
        sent = await self.call(set_volume, "Baisse la musique", action="baisser")
        assert sent is not None
        self.assertEqual(sent["action"], "set_music_volume")

    async def test_general_request_overrides_a_music_tool_call(self):
        sent = await self.call(set_music_volume, "Baisse le son", action="baisser")
        assert sent is not None
        self.assertEqual(sent["action"], "set_volume")

    async def test_model_music_choice_stands_when_the_parser_has_no_opinion(self):
        sent = await self.call(set_music_volume, "La musique me gêne", action="baisser")
        assert sent is not None
        self.assertEqual(sent["action"], "set_music_volume")


CLAIM = "Je vais lancer le jeu. Tu verras un timer."


class ClaimTests(unittest.TestCase):
    def test_claimed_actions(self):
        for text in (
            "Je vais lancer Sea Wolf Hunt.",
            "D'accord, je lance le jeu !",
            "C'est parti pour Escape !",
            "Je mets le volume à 50.",
            "Je te ramène au menu.",
            "I'll launch it now.",
            "Regler la musique à 30%.",
            "Je vais ajuster le son de la musique à 20 %.",
            "La musique est désormais à 100 % dans le cabinet.",
        ):
            with self.subTest(text=text):
                self.assertTrue(claims_action(text))

    def test_ordinary_replies(self):
        for text in (
            "Le foot, c'est un super sport !",
            "Pour lancer un jeu, appuie sur la gâchette.",
            "Sea Wolf Hunt se joue avec les manettes.",
            "Tu peux régler le volume dans la carte Paramètres.",
        ):
            with self.subTest(text=text):
                self.assertFalse(claims_action(text))


class ActionTurnTests(unittest.IsolatedAsyncioTestCase):
    """On an action turn, the model's text is held until it is known whether it acted."""

    def setUp(self):
        self.cabinet = Cabinet()
        self.llm = BoundedOllamaLLMService(
            limits={
                "read_timeout_secs": 1,
                "connect_timeout_secs": 1,
                "turn_timeout_secs": 5,
                "max_retries": 0,
            },
            history={"max_messages": 24, "max_characters": 24000},
            tool_gate=offer_tools,
            action_rescue=rescue_action,
            action_fallback=say("fr", "not_understood"),
            claims_action=claims_action,
            settings=BoundedOllamaLLMService.Settings(model="fake", max_tokens=160),
        )
        self.pushed: list = []

        async def record(_, frame, direction=None):
            self.pushed.append(frame)

        patcher = patch.object(LLMService, "push_frame", record)
        patcher.start()
        self.addCleanup(patcher.stop)

    async def run_model(self, text: "str | LLMContext", *, calls_tool: bool, reply: str = CLAIM):
        async def fake_model(llm, _context):
            for start in range(0, len(reply), 5):
                await llm.push_frame(LLMTextFrame(reply[start : start + 5]))
            if calls_tool:
                await llm.push_frame(FunctionCallsStartedFrame(function_calls=[]))

        worker = SimpleNamespace(app_resources=self.cabinet.bridge)
        with (
            patch.object(OLLamaLLMService, "_process_context", fake_model),
            patch.object(BoundedOllamaLLMService, "pipeline_worker", worker, create=True),
        ):
            await self.llm._process_context(text if isinstance(text, LLMContext) else context(text))

    def spoken(self) -> str:
        return "".join(f.text for f in self.pushed if isinstance(f, (LLMTextFrame, TTSSpeakFrame)))

    async def test_unclear_request_without_a_tool_call_is_not_understood(self):
        await self.run_model("Mets-moi un truc", calls_tool=False)
        self.assertEqual(self.spoken(), say("fr", "not_understood"))

    async def test_chat_that_uses_an_action_word_is_spoken(self):
        reply = "Le foot, c'est un super sport ! Moi, je préfère les torpilles."
        await self.run_model("Je joue souvent au foot", calls_tool=False, reply=reply)
        self.assertEqual(self.spoken(), reply)
        self.assertEqual(self.cabinet.rtvi.sent, [])

    async def test_answer_about_the_volume_is_spoken(self):
        reply = "Tu peux aussi régler le volume dans la carte Paramètres du menu."
        await self.run_model("Mets le volume comment déjà", calls_tool=False, reply=reply)
        self.assertEqual(self.spoken(), reply)

    async def test_clear_request_without_a_tool_call_is_rescued(self):
        await self.run_model("Lance Sea Wolf Hunt", calls_tool=False)
        self.assertEqual(self.cabinet.rtvi.sent[-1]["game"], "Sea Wolf Hunt")
        self.assertTrue(self.spoken().startswith("D'accord, je lance Sea Wolf Hunt. "))

    async def test_chatter_around_a_tool_call_is_dropped(self):
        await self.run_model("Mets-moi un truc", calls_tool=True)
        self.assertEqual(self.spoken(), "")
        self.assertEqual(self.cabinet.rtvi.sent, [])

    async def test_json_tool_call_written_as_text_is_never_spoken(self):
        reply = 'Pour viser, tu tournes la tête. {"name": "lancer_jeu"}'
        await self.run_model("Comment on vise dans Classic ?", calls_tool=False, reply=reply)
        self.assertEqual(self.spoken(), "Pour viser, tu tournes la tête. ")
        self.assertEqual(self.cabinet.rtvi.sent, [])

    async def test_correction_with_a_json_reply_launches_the_named_game(self):
        reply = 'Désolé ! Je vais essayer à nouveau. {"name": "lancer_jeu", "parameters": {}}'
        await self.run_model("Non, j'ai dit Sea Wolf Classic.", calls_tool=False, reply=reply)
        self.assertEqual(self.cabinet.rtvi.sent[-1]["game"], "Sea Wolf Classic")
        self.assertTrue(self.spoken().startswith("D'accord, je lance Sea Wolf Classic. "))

    async def test_unrescued_json_reply_is_not_understood(self):
        reply = 'Bien sûr ! {"name": "lancer_jeu", "parameters": {}}'
        await self.run_model("Mets-moi un truc", calls_tool=False, reply=reply)
        self.assertEqual(self.spoken(), say("fr", "not_understood"))

    async def test_json_only_reply_to_chat_is_not_understood(self):
        await self.run_model("Raconte une blague", calls_tool=False, reply='{"name": "lancer_jeu"}')
        self.assertEqual(self.spoken(), say("fr", "not_understood"))

    async def test_another_after_a_launch_with_a_json_reply_launches_another_game(self):
        ctx = conversation(
            ("user", "Lance Sea Wolf Hunt"),
            ("assistant", "D'accord, je lance Sea Wolf Hunt. Bonne chasse !"),
            ("user", "Un autre !"),
        )
        await self.run_model(ctx, calls_tool=False, reply='{"name": "lancer_jeu"}')
        self.assertNotEqual(self.cabinet.rtvi.sent[-1]["game"], "Sea Wolf Hunt")
        self.assertTrue(self.spoken().startswith("D'accord, je lance Sea Wolf "))

    async def test_fallback_and_rescued_confirmation_follow_runtime_language(self):
        self.llm._action_fallback = lambda: say(self.llm.response_language, "not_understood")
        for code in ("en", "fr", "en"):
            self.llm.response_language = code
            self.cabinet.bridge.language = code
            self.pushed.clear()
            await self.run_model("Mets-moi un truc", calls_tool=False)
            self.assertEqual(self.spoken(), say(code, "not_understood"))
            self.pushed.clear()
            await self.run_model("Launch Sea Wolf Hunt", calls_tool=False)
            self.assertTrue(self.spoken().startswith(say(code, "launch", game="Sea Wolf Hunt")))

    async def test_ordinary_questions_are_spoken_normally(self):
        await self.run_model("Comment on vise dans Hunt ?", calls_tool=False)
        self.assertEqual(self.spoken(), CLAIM)


if __name__ == "__main__":
    unittest.main()


def conversation(*messages: tuple[Literal["user", "assistant"], str]) -> LLMContext:
    return LLMContext(
        messages=[
            {"role": "user", "content": text}
            if role == "user"
            else {"role": "assistant", "content": text}
            for role, text in messages
        ]
    )


class ContextLaunchTests(unittest.TestCase):
    def test_launch_it_after_one_recommendation(self):
        ctx = conversation(
            ("user", "Conseille-moi"),
            ("assistant", "Si tu aimes les réflexes, essaie Sea Wolf Escape. Bonne fuite !"),
            ("user", "D'accord, lance-le !"),
        )
        self.assertEqual(
            player_command(ctx), ArcadeCommand("lancer_jeu", {"jeu": "sea_wolf_escape"})
        )

    def test_launch_without_a_game_is_never_guessed(self):
        for agent in ("Les quatre jeux sont Classic, Reborn, Escape et Hunt.", "Bonjour !"):
            with self.subTest(agent=agent):
                ctx = conversation(
                    ("user", "Salut"),
                    ("assistant", agent),
                    ("user", "Lance, c'est quoi, fais-skip ?"),
                )
                self.assertEqual(player_command(ctx), ArcadeCommand("preciser", {}))

    def test_named_game_and_random_still_win(self):
        ctx = conversation(
            ("assistant", "Essaie Sea Wolf Escape."), ("user", "Non, lance Sea Wolf Hunt")
        )
        self.assertEqual(player_command(ctx), ArcadeCommand("lancer_jeu", {"jeu": "sea_wolf_hunt"}))
        ctx = conversation(
            ("assistant", "Essaie Sea Wolf Escape."), ("user", "Lance un jeu au hasard")
        )
        command = player_command(ctx)
        assert command is not None
        self.assertTrue(command.picked)

    def test_a_described_game_is_left_to_the_model(self):
        ctx = conversation(("assistant", "Bonjour !"), ("user", "Lance le jeu avec le monstre"))
        self.assertIsNone(player_command(ctx))

    def test_unnamed_launch_by_the_model_asks_which_game(self):
        params = Mock(
            spec=FunctionCallParams,
            arguments={"jeu": "sea_wolf_hunt"},
            context=conversation(
                ("assistant", "Bonjour !"), ("user", "Lance, c'est quoi, fais-skip ?")
            ),
        )
        self.assertEqual(_checked_arguments(params, "lancer_jeu"), {"jeu": None})

    def test_misheard_sea_wolf_name_is_left_to_the_model(self):
        ctx = conversation(
            ("assistant", "Bonjour !"), ("user", "Parfait, maintenant lance Sea Wolf Freeborn.")
        )
        self.assertEqual(
            player_command(ctx), ArcadeCommand("lancer_jeu", {"jeu": "sea_wolf_reborn"})
        )
        ctx = conversation(("assistant", "Bonjour !"), ("user", "Lance Sea Wolf Truc."))
        self.assertIsNone(player_command(ctx))

    def test_answer_to_which_game_launches_it(self):
        for question in (say("fr", "game_not_understood"), say("fr", "which_game")):
            with self.subTest(question=question):
                ctx = conversation(
                    ("user", "Lance, c'est quoi ?"), ("assistant", question), ("user", "Reborn")
                )
                self.assertEqual(
                    player_command(ctx), ArcadeCommand("lancer_jeu", {"jeu": "sea_wolf_reborn"})
                )
                self.assertTrue(offer_tools(ctx))

    def test_a_game_name_alone_is_not_a_launch_otherwise(self):
        ctx = conversation(("user", "Salut"), ("assistant", "Salut !"), ("user", "Reborn"))
        self.assertIsNone(player_command(ctx))
        self.assertFalse(offer_tools(ctx))

    def test_another_needs_a_previous_launch(self):
        launched = conversation(
            ("user", "Lance Sea Wolf Hunt"),
            ("assistant", "D'accord, je lance Sea Wolf Hunt."),
            ("user", "J'ai dit un autre."),
        )
        command = player_command(launched)
        assert command is not None
        self.assertEqual(command.tool, "lancer_jeu")
        self.assertNotEqual(command.arguments["jeu"], "sea_wolf_hunt")
        chat = conversation(
            ("user", "Une blague"), ("assistant", "Haha !"), ("user", "Une autre !")
        )
        self.assertIsNone(player_command(chat))

    def test_correction_without_a_game_is_not_an_action(self):
        self.assertFalse(offer_tools(conversation(("user", "Non, c'est que j'ai dit un truc."))))
        self.assertTrue(offer_tools(conversation(("user", "Non, j'ai dit Sea Wolf Classic."))))

    def test_menu_is_never_chosen_unasked(self):
        params = Mock(
            spec=FunctionCallParams,
            arguments={"jeu": "menu"},
            context=conversation(
                ("user", "Non, c'est que j'ai dit un autre et tu n'as rien répondu.")
            ),
        )
        self.assertTrue(_checked_arguments(params, "lancer_jeu").get("unclear"))

    def test_questions_are_not_commands(self):
        ctx = conversation(
            ("assistant", "Essaie Sea Wolf Escape."), ("user", "C'est quoi ce jeu ?")
        )
        self.assertIsNone(player_command(ctx))
