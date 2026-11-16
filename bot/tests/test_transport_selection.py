"""Transport CLI contracts without loading models or opening audio devices."""

import contextlib
import importlib.util
import io
import os
import subprocess
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from pipecat.runner.types import SmallWebRTCRunnerArguments

from pixelpilot import cli as bot

HAS_LOCAL_AUDIO = importlib.util.find_spec("pyaudio") is not None


class TransportSelectionTests(unittest.TestCase):
    def test_language_flag_sets_server_default_and_is_not_forwarded(self):
        with (
            patch.dict(os.environ, {}, clear=True),
            patch.object(sys, "argv", ["bot.py", "--language", "en"]),
            patch(
                "pipecat.runner.run.main",
                side_effect=lambda: self.assertNotIn("--language", sys.argv),
            ),
        ):
            bot.main()
            self.assertEqual(os.environ["PIXELPILOT_LANGUAGE"], "en")

    def test_script_exports_webrtc_handler_for_runner_discovery(self):
        import bot as entrypoint

        self.assertIs(entrypoint.bot, bot.bot)

    def test_plain_launch_uses_paired_endpoint_and_config(self):
        seen = []
        with (
            patch.dict(os.environ, {"PIXELPILOT_CONFIG": "/missing/stale-config.yaml"}),
            patch.object(sys, "argv", ["bot.py"]),
            patch("pipecat.runner.run.main", side_effect=lambda: seen.append(sys.argv.copy())),
        ):
            bot.main()
            self.assertEqual(os.environ["PIXELPILOT_CONFIG"], str(bot.BOT_DIR / "config.yaml"))
            self.assertIsNone(bot.load_config()["runtime"]["webrtc_idle_timeout_secs"])
            self.assertTrue(bot.load_config()["logging"]["log_conversations"])
        self.assertEqual(seen, [["bot.py", "-t", "webrtc", "--host", "0.0.0.0", "--port", "7860"]])

    def test_explicit_config_is_preserved(self):
        config_path = bot.BOT_DIR / "config.yaml"
        with (
            patch.dict(os.environ),
            patch.object(sys, "argv", ["bot.py", "--config", str(config_path)]),
            patch("pipecat.runner.run.main"),
        ):
            bot.main()
            self.assertEqual(os.environ["PIXELPILOT_CONFIG"], str(config_path))
            self.assertIsNone(bot.load_config()["runtime"]["webrtc_idle_timeout_secs"])
            self.assertTrue(bot.load_config()["logging"]["log_conversations"])

    def test_paired_defaults_preserve_runner_override_spellings(self):
        self.assertEqual(
            bot.paired_webrtc_options(["--host=127.0.0.1", "--port=7861"]),
            ["--host=127.0.0.1", "--port=7861"],
        )
        self.assertEqual(
            bot.paired_webrtc_options(["--host", "127.0.0.1"]),
            ["--port", "7860", "--host", "127.0.0.1"],
        )
        self.assertEqual(
            bot.paired_webrtc_options(["--port=7861"]),
            ["--host", "0.0.0.0", "--port=7861"],
        )

    def test_local_launch_retains_ordinary_config(self):
        with (
            patch.dict(os.environ),
            patch.object(sys, "argv", ["bot.py", "-t", "local"]),
            patch.object(bot, "run_local_bot", new_callable=AsyncMock) as local,
        ):
            bot.main()
            self.assertEqual(os.environ["PIXELPILOT_CONFIG"], str(bot.BOT_DIR / "config.yaml"))
            local.assert_awaited_once()

    def test_default_is_webrtc_and_runner_options_are_forwarded(self):
        argv = ["bot.py", "--host", "127.0.0.1", "--port", "7861"]
        seen = []
        with (
            patch.object(sys, "argv", argv),
            patch("pipecat.runner.run.main", side_effect=lambda: seen.append(sys.argv.copy())),
            patch.object(bot, "run_local_bot", new_callable=AsyncMock) as local,
        ):
            bot.main()
            self.assertIs(sys.argv, argv)

        self.assertEqual(
            seen,
            [["bot.py", "-t", "webrtc", "--host", "127.0.0.1", "--port", "7861"]],
        )
        local.assert_not_awaited()

    def test_explicit_webrtc_accepts_both_flag_spellings(self):
        for option in [["-t", "webrtc"], ["--transport=webrtc"]]:
            with (
                self.subTest(option=option),
                patch.object(sys, "argv", ["bot.py", *option]),
                patch("pipecat.runner.run.main") as runner,
            ):
                bot.main()
                runner.assert_called_once_with()

    @unittest.skipUnless(HAS_LOCAL_AUDIO, "Install --extra local for PortAudio tests")
    def test_local_uses_shared_pipeline_without_starting_web_server(self):
        transport = SimpleNamespace(close=lambda: None, input=lambda: object())
        config = bot.load_config()
        with (
            patch.object(sys, "argv", ["bot.py", "-t", "local"]),
            patch.object(bot, "load_config", return_value=config),
            patch.object(bot, "configure_logging"),
            patch(
                "pixelpilot.local_audio.ValidatedLocalAudioTransport", return_value=transport
            ) as local_transport,
            patch.object(bot, "run_bot", new_callable=AsyncMock) as run_bot,
            patch("pipecat.runner.run.main") as runner,
        ):
            bot.main()

        runner.assert_not_called()
        run_bot.assert_awaited_once()
        await_args = run_bot.await_args
        assert await_args is not None
        actual_transport, runner_args, actual_config = await_args.args
        self.assertIs(actual_transport, transport)
        self.assertEqual(actual_config["session_language"].code, "fr")
        self.assertNotIn("session_language", config)
        self.assertTrue(runner_args.handle_sigint)
        self.assertTrue(runner_args.handle_sigterm)
        params = local_transport.call_args.args[0]
        self.assertEqual(params.input_device_index, config["audio"]["input_device_index"])
        self.assertEqual(params.output_device_index, config["audio"]["output_device_index"])
        self.assertIsNotNone(params.audio_in_filter)

    def test_local_rejects_server_options(self):
        with (
            patch.object(sys, "argv", ["bot.py", "-t", "local", "--port", "7861"]),
            contextlib.redirect_stderr(io.StringIO()),
            self.assertRaises(SystemExit) as error,
        ):
            bot.main()
        self.assertEqual(error.exception.code, 2)

    def test_unsupported_transport_fails_before_starting_services(self):
        with (
            patch.object(sys, "argv", ["bot.py", "-t", "daily"]),
            contextlib.redirect_stderr(io.StringIO()),
            self.assertRaises(SystemExit) as error,
        ):
            bot.main()
        self.assertEqual(error.exception.code, 2)


class WebRTCLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def test_invalid_language_closes_peer_before_filter_or_model_startup(self):
        connection = SimpleNamespace(disconnect=AsyncMock())
        for body in ({"language": None}, {"language": "de"}, "en"):
            args = SmallWebRTCRunnerArguments(webrtc_connection=connection, body=body)
            with (
                patch("pixelpilot.audio_filters.build_input_filter") as audio_filter,
                patch.object(bot, "run_bot", new_callable=AsyncMock) as pipeline,
                self.assertRaises(ValueError),
            ):
                await bot.bot(args)
            audio_filter.assert_not_called()
            pipeline.assert_not_awaited()
        self.assertEqual(connection.disconnect.await_count, 3)

    async def test_sequential_client_languages_reach_pipeline_without_leaking(self):
        with (
            patch("pipecat.transports.smallwebrtc.transport.SmallWebRTCTransport"),
            patch.object(bot, "configure_logging"),
            patch.object(bot, "run_bot", new_callable=AsyncMock) as pipeline,
        ):
            for code in ("en", "fr", "en"):
                connection = SimpleNamespace(disconnect=AsyncMock())
                await bot.bot(
                    SmallWebRTCRunnerArguments(
                        webrtc_connection=connection, body={"language": code}
                    )
                )
                called = pipeline.await_args
                assert called is not None
                self.assertEqual(called.args[2]["session_language"].code, code)
                connection.disconnect.assert_awaited_once()

    async def test_cleanup_failure_does_not_replace_the_original_model_error(self):
        connection = SimpleNamespace(disconnect=AsyncMock(side_effect=OSError("peer close")))
        args = SmallWebRTCRunnerArguments(webrtc_connection=connection)
        with (
            patch("pipecat.transports.smallwebrtc.transport.SmallWebRTCTransport"),
            patch.object(bot, "configure_logging"),
            patch.object(bot.logger, "exception"),
            patch.object(bot, "run_bot", new_callable=AsyncMock, side_effect=RuntimeError("model")),
            self.assertRaisesRegex(RuntimeError, "model"),
        ):
            await bot.bot(args)
        connection.disconnect.assert_awaited_once()

    async def test_model_startup_failure_closes_the_peer(self):
        connection = SimpleNamespace(disconnect=AsyncMock())
        args = SmallWebRTCRunnerArguments(webrtc_connection=connection)
        with (
            patch("pipecat.transports.smallwebrtc.transport.SmallWebRTCTransport"),
            patch.object(bot, "configure_logging"),
            patch.object(bot, "run_bot", new_callable=AsyncMock, side_effect=RuntimeError("model")),
            self.assertRaisesRegex(RuntimeError, "model"),
        ):
            await bot.bot(args)
        connection.disconnect.assert_awaited_once()

    async def test_configuration_failure_also_closes_the_peer(self):
        connection = SimpleNamespace(disconnect=AsyncMock())
        args = SmallWebRTCRunnerArguments(webrtc_connection=connection)
        with (
            patch.object(bot, "load_config", side_effect=ValueError("configuration")),
            self.assertRaisesRegex(ValueError, "configuration"),
        ):
            await bot.bot(args)
        connection.disconnect.assert_awaited_once()


@unittest.skipUnless(sys.platform == "linux", "Native probe suppression is Linux-only")
class AudioProbeLoggingTests(unittest.TestCase):
    def test_successful_probe_is_quiet_and_runtime_errors_remain_visible(self):
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "from pixelpilot import cli as bot\nimport os\n"
                "with bot._quiet_audio_probe():\n"
                "    os.write(2, b'probe noise\\n')\n"
                "os.write(2, b'runtime error\\n')",
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("probe noise", result.stderr)
        self.assertIn("runtime error", result.stderr)

    def test_initialization_failure_replays_diagnostics_and_exception(self):
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "from pixelpilot import cli as bot\nimport os\n"
                "with bot._quiet_audio_probe():\n"
                "    os.write(2, b'initialization detail\\n')\n"
                "    raise RuntimeError('audio initialization failed')",
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("initialization detail", result.stderr)
        self.assertIn("RuntimeError: audio initialization failed", result.stderr)


if __name__ == "__main__":
    unittest.main()
