#
# Copyright (c) 2024–2025, Daily
#
# SPDX-License-Identifier: BSD 2-Clause License
#

"""Start the paired SeaWolf WebRTC agent (default) or local microphone audio."""

from __future__ import annotations

import argparse
import asyncio
import importlib
import os
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

from dotenv import load_dotenv
from loguru import logger

from .localization import configure_session, resolve_language
from .session_guard import SessionBusyError, session_slot
from .settings import BOT_DIR, load_config

if TYPE_CHECKING:
    from loguru import Record
    from pipecat.runner.types import RunnerArguments


SEA_WOLF_BIND_HOST = "0.0.0.0"
SEA_WOLF_PORT = 7860


async def run_bot(transport, runner_args, config):
    # Keep --help and configuration validation independent of ML/audio imports.
    from .voice_pipeline import run_bot as run_pipeline

    await run_pipeline(transport, runner_args, config)


def _console_log_record(record: Record) -> bool:
    # Model/startup and third-party logs also share the console sink, before a
    # conversation exists. Session contextualization overrides this fallback.
    record["extra"].setdefault("session_id", "-")
    return True


def configure_logging(config: dict[str, Any]) -> None:
    """Use the configured level and show the owning conversation on each line."""
    logger.remove()
    logger.add(
        sys.stderr,
        level=config["logging"]["level"],
        filter=_console_log_record,
        format=(
            "<green>{time:YYYY-MM-DD HH:mm:ss.SSS}</green> | "
            "<level>{level:<8}</level> | session={extra[session_id]} | "
            "<level>{message}</level>"
        ),
    )


@contextmanager
def _quiet_audio_probe():
    """Quiet successful Linux device discovery; replay diagnostics on failure."""
    if sys.platform != "linux":
        yield
        return
    with tempfile.TemporaryFile() as messages:
        original_stderr = os.dup(2)
        try:
            os.dup2(messages.fileno(), 2)
            yield
        except BaseException:
            os.dup2(original_stderr, 2)
            messages.seek(0)
            sys.stderr.write(messages.read().decode(errors="replace"))
            raise
        finally:
            os.dup2(original_stderr, 2)
            os.close(original_stderr)


async def bot(runner_args: RunnerArguments) -> None:
    """Handle one WebRTC session started by Pipecat's development runner."""
    from pipecat.runner.types import SmallWebRTCRunnerArguments
    from pipecat.transports.base_transport import TransportParams
    from pipecat.transports.smallwebrtc.transport import SmallWebRTCTransport

    from .audio_filters import build_input_filter

    if not isinstance(runner_args, SmallWebRTCRunnerArguments):
        raise ValueError("PixelPilot supports WebRTC and local audio only.")

    try:
        with session_slot():
            config = configure_session(load_config(), runner_args.body)
            configure_logging(config)
            audio_filter = build_input_filter(config["audio"], "webrtc")
            transport = SmallWebRTCTransport(
                webrtc_connection=runner_args.webrtc_connection,
                params=TransportParams(
                    audio_in_enabled=True,
                    audio_out_enabled=True,
                    audio_in_filter=audio_filter,
                ),
            )
            if audio_filter is not None:
                audio_filter.bind_processor(transport.input())
            await run_bot(transport, runner_args, config)
    except SessionBusyError as error:
        logger.warning("{}", error)
        runner_args.webrtc_connection.send_app_message(
            {"label": "pixelpilot", "type": "busy", "message": str(error)}
        )
    finally:
        # A failed model startup must also release the negotiated peer.
        original_error = sys.exception()
        try:
            await runner_args.webrtc_connection.disconnect()
        except Exception:
            logger.exception("Failed to disconnect WebRTC peer")
            if original_error is None:
                raise


async def run_local_bot() -> None:
    """Use the host devices and RNNoise with the same conversation pipeline."""
    from pipecat.runner.types import RunnerArguments

    from .audio_filters import build_input_filter

    try:
        from .local_audio import LocalAudioTransportParams, ValidatedLocalAudioTransport
    except ImportError as error:
        raise RuntimeError("Local audio requires: uv sync --extra local") from error

    config = configure_session(load_config())
    configure_logging(config)
    audio_filter = build_input_filter(config["audio"], "local")
    with _quiet_audio_probe():
        transport = ValidatedLocalAudioTransport(
            LocalAudioTransportParams(
                audio_in_enabled=True,
                audio_in_filter=audio_filter,
                audio_out_enabled=True,
                input_device_index=config["audio"]["input_device_index"],
                output_device_index=config["audio"]["output_device_index"],
            )
        )
    if audio_filter is not None:
        audio_filter.bind_processor(transport.input())
    runner_args = RunnerArguments()
    runner_args.handle_sigint = True
    runner_args.handle_sigterm = True
    try:
        await run_bot(transport, runner_args, config)
    finally:
        await asyncio.to_thread(transport.close)


def paired_webrtc_options(options: list[str]) -> list[str]:
    """Pin the companion Unity endpoint without requiring launch flags."""
    defaults: list[str] = []
    if not any(value == "--host" or value.startswith("--host=") for value in options):
        defaults.extend(["--host", SEA_WOLF_BIND_HOST])
    if not any(value == "--port" or value.startswith("--port=") for value in options):
        defaults.extend(["--port", str(SEA_WOLF_PORT)])
    return [*defaults, *options]


def main() -> None:
    """Select the audio transport and forward WebRTC server options."""
    parser = argparse.ArgumentParser(
        description="PixelPilot voice bot",
        epilog="WebRTC accepts --host, --port, --ice-servers and --allowed-origins.",
    )
    parser.add_argument(
        "-t",
        "--transport",
        choices=["webrtc", "local"],
        default="webrtc",
        help="Audio transport (default: webrtc)",
    )
    parser.add_argument("--config", type=Path, help="YAML configuration (default: config.yaml)")
    parser.add_argument("--profile", choices=["standard", "compact"], help="Inference profile")
    parser.add_argument(
        "--language", choices=["en", "fr"], help="Default session language (client flag wins)"
    )
    parser.add_argument(
        "--check", action="store_true", help="Validate configuration and Ollama model availability"
    )
    args, runner_options = parser.parse_known_args()
    load_dotenv(BOT_DIR / ".env", override=False)
    selected_config = args.config or BOT_DIR / "config.yaml"
    os.environ["PIXELPILOT_CONFIG"] = str(selected_config.resolve())
    if args.profile is not None:
        os.environ["PIXELPILOT_PROFILE"] = args.profile
    if args.language is not None:
        os.environ["PIXELPILOT_LANGUAGE"] = args.language

    config = load_config()
    selected_language = resolve_language(config)
    configure_logging(config)
    if args.check:
        if runner_options:
            parser.error("--check does not accept server options")
        from .services import check_ollama

        asyncio.run(check_ollama(config["ollama"]))
        logger.info(
            "Configuration is valid; Ollama model is available; default language={} voice={}",
            selected_language.code,
            selected_language.tts_voice,
        )
        return

    if args.transport == "local":
        if runner_options:
            parser.error(f"Local audio does not accept server options: {' '.join(runner_options)}")
        asyncio.run(run_local_bot())
        return

    # Import service code before HTTP begins accepting requests. Constructors
    # remain lazy, while the first client avoids blocking on cold ML imports.
    importlib.import_module("pixelpilot.voice_pipeline")
    from pipecat.runner.run import main as runner_main

    original_argv = sys.argv
    try:
        sys.argv = [sys.argv[0], "-t", "webrtc", *paired_webrtc_options(runner_options)]
        runner_main()
    finally:
        sys.argv = original_argv


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError) as error:
        logger.error("Startup/session failed: {}", error)
        raise SystemExit(1) from error
