"""Load settings without starting models, audio devices, or a web server."""

import contextlib
import copy
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

from pixelpilot import cli as bot
from pixelpilot.settings import CONFIG_PATH


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.environment = patch.dict(os.environ, {}, clear=True)
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.config = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))

    def load(self, config):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.yaml"
            path.write_text(yaml.safe_dump(config), encoding="utf-8")
            return bot.load_config(path)

    def test_language_profiles_provide_matching_recognition_and_synthesis(self):
        config = self.load(self.config)
        self.assertEqual(config["language"]["default"], "fr")
        self.assertEqual(config["language"]["profiles"]["en"]["tts_voice"], "af_heart")
        self.assertEqual(config["language"]["profiles"]["fr"]["tts_language"], "fr-FR")

    def test_legacy_language_fields_have_migration_instructions(self):
        for section, field, value in (
            ("whisper", "language", None),
            ("whisper", "initial_prompt", "game names"),
            ("kokoro", "voice", "af_heart"),
            ("kokoro", "language", "en-US"),
        ):
            config = copy.deepcopy(self.config)
            config[section][field] = value
            with (
                self.subTest(field=field),
                self.assertRaisesRegex(ValueError, rf"{section}\.{field}.*language.default"),
            ):
                self.load(config)

    def test_invalid_or_crossed_language_profiles_are_rejected(self):
        self.config["language"]["profiles"]["en"]["tts_language"] = "fr-FR"
        with self.assertRaisesRegex(ValueError, "language.profiles.en.tts_language"):
            self.load(self.config)

    def test_invalid_fields_fail_before_startup(self):
        cases = [
            ("logging", "level", 17),
            ("logging", "level", "VERBOSE"),
            ("wake", "enabled", "false"),
            ("wake", "phrases", [" "]),
            ("wake", "timeout", 0),
            ("whisper", "device", "gpu"),
            ("whisper", "model", ""),
            ("whisper", "transcription_wait_secs", 0),
            ("language", "default", "de"),
            ("ollama", "max_tokens", True),
            ("ollama", "turn_timeout_secs", float("inf")),
            ("ollama", "host", "http://localhost:11434"),
            ("kokoro", "speed", 3.0),
            ("kokoro", "audio_context_timeout_secs", 0),
            ("audio", "input_device_index", -1),
            ("audio", "input_filter", "unknown"),
            ("audio", "isolation_threads", 0),
            ("audio", "isolation_chunk_ms", 10),
            ("vad", "confidence", 1.1),
            ("vad", "min_volume", -0.1),
            ("vad", "start_secs", 0.0),
            ("vad", "stop_secs", float("nan")),
            ("runtime", "heartbeat_timeout_secs", 1.0),
            ("runtime", "language_change_timeout_secs", 0),
        ]
        for section, field, value in cases:
            with self.subTest(field=f"{section}.{field}", value=value):
                config = copy.deepcopy(self.config)
                config[section][field] = value
                with self.assertRaisesRegex(ValueError, f"{section}.{field}"):
                    self.load(config)

    def test_missing_or_unknown_sections_and_null_sections_are_rejected(self):
        for changed in ("missing", "unknown", "null"):
            with self.subTest(changed=changed):
                config = copy.deepcopy(self.config)
                if changed == "missing":
                    del config["ollama"]
                elif changed == "unknown":
                    config["typo"] = {}
                else:
                    config["ollama"] = None
                with self.assertRaises(ValueError):
                    self.load(config)

    def test_cpu_float16_and_empty_enabled_wake_phrases_are_rejected(self):
        self.config["whisper"].update(device="cpu", compute_type="float16")
        with self.assertRaisesRegex(ValueError, "CPU Whisper"):
            self.load(self.config)
        self.config["whisper"]["compute_type"] = "int8"
        self.config["wake"].update(enabled=True, phrases=[])
        with self.assertRaisesRegex(ValueError, "wake"):
            self.load(self.config)

    def test_environment_overrides_are_validated(self):
        with patch.dict(os.environ, {"LOG_LEVEL": "nonsense"}):
            with self.assertRaisesRegex(ValueError, "logging.level"):
                self.load(self.config)
        with patch.dict(os.environ, {"OLLAMA_BASE_URL": "not a URL"}):
            with self.assertRaisesRegex(ValueError, "ollama.host"):
                self.load(self.config)

    def test_watchdog_does_not_preempt_a_valid_generation_budget(self):
        self.config["runtime"]["heartbeat_timeout_secs"] = 30.0
        with self.assertRaisesRegex(ValueError, "heartbeat_timeout_secs.*turn_timeout_secs"):
            self.load(self.config)

    def test_voice_isolation_requires_an_explicit_player_reference(self):
        self.config["audio"]["input_filter"] = "voxlock"
        with self.assertRaisesRegex(ValueError, "audio.speaker_sample"):
            self.load(self.config)

    def test_older_settings_preserve_filter_and_vad_defaults(self):
        self.config.pop("vad")
        self.config["audio"] = {"noise_reduction": True}
        config = self.load(self.config)
        self.assertEqual(config["audio"]["input_filter"], "auto")
        self.assertEqual(
            config["vad"],
            {
                "confidence": 0.7,
                "min_volume": 0.6,
                "start_secs": 0.2,
                "stop_secs": 0.2,
            },
        )

    def test_compact_profile_is_opt_in_and_keeps_multilingual_recognition(self):
        self.assertEqual(self.load(self.config)["whisper"]["model"], "large-v3-turbo")
        with patch.dict(os.environ, {"PIXELPILOT_PROFILE": "compact"}):
            whisper = self.load(self.config)["whisper"]
        self.assertEqual(
            (whisper["model"], whisper["device"], whisper["compute_type"]), ("base", "cpu", "int8")
        )
        self.assertNotIn("language", whisper)
        self.assertEqual(
            self.load(self.config)["language"]["profiles"], self.config["language"]["profiles"]
        )

    def test_invalid_root_is_rejected_with_the_file_path(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.yaml"
            path.write_text("- invalid\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "config.yaml must contain a YAML mapping"):
                bot.load_config(path)

    def test_help_does_not_load_the_configuration(self):
        with (
            patch.object(sys, "argv", ["bot.py", "--help"]),
            patch.object(bot, "load_config", side_effect=AssertionError("unexpected config read")),
            contextlib.redirect_stdout(io.StringIO()),
            self.assertRaises(SystemExit) as result,
        ):
            bot.main()
        self.assertEqual(result.exception.code, 0)
