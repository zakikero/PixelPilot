"""Application language contracts, independent of audio hardware and models."""

import os
import unittest
from typing import cast
from unittest.mock import patch

from pixelpilot.localization import (
    LanguageCode,
    configure_session,
    resolve_language,
    session_language,
)
from pixelpilot.prompts import system_instruction
from pixelpilot.settings import load_config


class LanguageTests(unittest.TestCase):
    def setUp(self):
        environment = patch.dict(os.environ, {}, clear=True)
        environment.start()
        self.addCleanup(environment.stop)
        self.config = load_config()

    def test_no_flag_keeps_french_and_unrelated_metadata_is_accepted(self):
        for body in (None, {}, {"player": "test"}):
            selected = resolve_language(self.config, body)
            self.assertEqual((selected.code, selected.tts_voice), ("fr", "ff_siwis"))

    def test_client_preference_wins_over_server_default(self):
        with patch.dict(os.environ, {"PIXELPILOT_LANGUAGE": "fr"}):
            selected = resolve_language(self.config, {"language": "en", "player": "test"})
        self.assertEqual(selected.source, "client")
        self.assertEqual((selected.code, selected.tts_language), ("en", "en-US"))

    def test_environment_overrides_configured_default(self):
        with patch.dict(os.environ, {"PIXELPILOT_LANGUAGE": "en"}):
            self.assertEqual(resolve_language(self.config).code, "en")

    def test_explicit_invalid_values_never_fall_back(self):
        for value in (None, "", "EN", "en-US", "de", True, 1, [], {}):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "Invalid language"):
                resolve_language(self.config, {"language": value})
        for body in (False, 1, [], "en"):
            with self.subTest(body=body), self.assertRaisesRegex(ValueError, "request_data"):
                resolve_language(self.config, body)
        with patch.dict(os.environ, {"PIXELPILOT_LANGUAGE": ""}):
            with self.assertRaisesRegex(ValueError, "Invalid language"):
                resolve_language(self.config)

    def test_session_language_and_configuration_are_isolated(self):
        english = configure_session(self.config, {"language": "en"})
        french = configure_session(self.config, {"language": "fr"})
        english["language"]["profiles"]["fr"]["tts_voice"] = "changed"
        with patch.dict(os.environ, {"PIXELPILOT_LANGUAGE": "fr"}):
            self.assertEqual(session_language(english).code, "en")
        self.assertEqual(session_language(french).tts_voice, "ff_siwis")
        self.assertEqual(self.config["language"]["profiles"]["fr"]["tts_voice"], "ff_siwis")
        self.assertNotIn("session_language", self.config)

    def test_both_prompts_preserve_facts_without_automatic_switch_instructions(self):
        knowledge = self.config["ollama"]["system_instruction"]
        for language, marker in (("en", "English (en)"), ("fr", "French (fr)")):
            prompt = system_instruction(knowledge, cast(LanguageCode, language))
            self.assertIn(marker, prompt)
            self.assertIn("1800 points", prompt)
            self.assertIn("right hand controls the harpoon", prompt)
            self.assertIn("left hand controls torpedoes", prompt)
            self.assertNotIn("Passe à l’anglais", prompt)
            self.assertNotIn("Parle français par défaut", prompt)


if __name__ == "__main__":
    unittest.main()
