import asyncio
import unittest

from pixelpilot.pronunciation import respell, respell_for_tts


class RespellTests(unittest.TestCase):
    def test_game_names(self):
        cases = {
            "D'accord, je lance Sea Wolf Hunt.": "D'accord, je lance Si Woulf Heunnte.",
            "Lequel : Classic, Reborn, Escape ou Hunt ?": "Lequel : Classic, Ribôrne, Isképe ou Heunnte ?",
            "Bienvenue sur Seawolf Escape !": "Bienvenue sur Si Woulf Isképe !",
            "SEA-WOLF REBORN": "Si Woulf Ribôrne",
            "Fan de Temple Run ou de Subway Surfers ?": "Fan de Tèmpeul Reunn ou de Seub-wé Seur-feurse ?",
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(respell(text), expected)

    def test_other_words_are_untouched(self):
        for text in ("Les chasseurs huntent", "Une escapade en mer", "Classique et rebornage"):
            with self.subTest(text=text):
                self.assertEqual(respell(text), text)

    def test_pipecat_transform(self):
        self.assertEqual(
            asyncio.run(respell_for_tts("Sea Wolf Hunt", "sentence")), "Si Woulf Heunnte"
        )


if __name__ == "__main__":
    unittest.main()
