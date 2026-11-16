"""Validate settings before opening devices or loading inference models."""

import os
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from .player_context import GameId

BOT_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = BOT_DIR / "config.yaml"
Nonblank = Annotated[str, Field(min_length=1, pattern=r"\S")]
Positive = Annotated[float, Field(gt=0, allow_inf_nan=False)]


class SettingsModel(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", validate_default=True)


class AudioSettings(SettingsModel):
    input_device_index: Annotated[int, Field(ge=0)] | None = None
    output_device_index: Annotated[int, Field(ge=0)] | None = None
    noise_reduction: bool = True
    input_filter: Literal["auto", "none", "rnnoise", "voxlock"] = "auto"
    # A clean recording of the current player's voice; never auto-enroll a crowd.
    speaker_sample: Nonblank | None = None
    isolation_model_dir: Nonblank | None = None
    isolation_chunk_ms: Annotated[int, Field(ge=40, le=320, multiple_of=8)] = 80
    isolation_threads: Annotated[int, Field(ge=1, le=8)] = 2

    @model_validator(mode="after")
    def reference_for_isolation(self):
        if self.input_filter == "voxlock" and not self.speaker_sample:
            raise ValueError(
                "audio.speaker_sample must name a clean 3–30 second recording for voxlock"
            )
        return self


class VADSettings(SettingsModel):
    confidence: Annotated[float, Field(gt=0, le=1, allow_inf_nan=False)] = 0.7
    min_volume: Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)] = 0.6
    start_secs: Annotated[Positive, Field(ge=0.032, le=1)] = 0.2
    stop_secs: Annotated[Positive, Field(ge=0.032, le=2)] = 0.2


class WhisperSettings(SettingsModel):
    model: Nonblank
    device: Literal["cpu", "cuda", "auto"]
    compute_type: Literal[
        "default",
        "auto",
        "int8",
        "int8_float32",
        "int8_float16",
        "int8_bfloat16",
        "int16",
        "float16",
        "bfloat16",
        "float32",
    ]
    hotwords: Nonblank | None = None
    max_segment_secs: Annotated[Positive, Field(le=120)] = 30.0
    max_pending_segments: Annotated[int, Field(ge=1, le=10)] = 2
    transcription_wait_secs: Annotated[Positive, Field(le=120)] = 30.0

    @model_validator(mode="after")
    def compatible_compute(self):
        if self.device == "cpu" and self.compute_type in {"float16", "int8_float16"}:
            raise ValueError("CPU Whisper requires int8, int8_float32, float32, auto or default")
        return self


class OllamaSettings(SettingsModel):
    host: Nonblank
    model: Nonblank
    system_instruction: Nonblank
    temperature: Annotated[float, Field(ge=0, le=2, allow_inf_nan=False)]
    max_tokens: Annotated[int, Field(ge=1, le=4096)] = 160
    connect_timeout_secs: Positive = 3.0
    read_timeout_secs: Positive = 15.0
    turn_timeout_secs: Positive = 60.0
    max_retries: Annotated[int, Field(ge=0, le=2)] = 1

    @field_validator("host")
    @classmethod
    def compatible_url(cls, value: str) -> str:
        url = urlsplit(value)
        if (
            url.scheme not in {"http", "https"}
            or not url.hostname
            or url.username
            or url.password
            or url.query
            or url.fragment
            or not url.path.rstrip("/").endswith("/v1")
        ):
            raise ValueError("use an HTTP(S) Ollama base URL ending in /v1")
        return value.rstrip("/")


class KokoroSettings(SettingsModel):
    speed: Annotated[float, Field(ge=0.5, le=2.0, allow_inf_nan=False)]
    audio_context_timeout_secs: Annotated[Positive, Field(le=120)] = 30.0


class LanguageProfileSettings(SettingsModel):
    tts_voice: Nonblank
    tts_language: Nonblank
    stt_initial_prompt: Nonblank | None = None


class LanguageProfiles(SettingsModel):
    en: LanguageProfileSettings = Field(
        default_factory=lambda: LanguageProfileSettings(
            tts_voice="af_heart",
            tts_language="en-US",
            stt_initial_prompt="Sea Wolf games: Classic, Reborn, Escape and Hunt.",
        )
    )
    fr: LanguageProfileSettings = Field(
        default_factory=lambda: LanguageProfileSettings(
            tts_voice="ff_siwis",
            tts_language="fr-FR",
            stt_initial_prompt="Les jeux Sea Wolf : Classic, Reborn, Escape et Hunt.",
        )
    )

    @model_validator(mode="after")
    def matching_languages(self):
        for code, profile in (("en", self.en), ("fr", self.fr)):
            if (
                profile.tts_language
                not in {
                    "en": {"en", "en-US", "en-GB"},
                    "fr": {"fr", "fr-FR", "fr-CA", "fr-BE", "fr-CH"},
                }[code]
            ):
                raise ValueError(f"language.profiles.{code}.tts_language must match {code}")
        return self


class LanguageSettings(SettingsModel):
    default: Literal["en", "fr"] = "fr"
    profiles: LanguageProfiles = Field(default_factory=LanguageProfiles)


class WakeSettings(SettingsModel):
    enabled: bool = False
    phrases: list[Nonblank] = Field(default_factory=list)
    timeout: Positive = 5.0

    @model_validator(mode="after")
    def phrases_when_enabled(self):
        if self.enabled and not self.phrases:
            raise ValueError("enabled wake detection requires at least one nonblank phrase")
        return self


class LoggingSettings(SettingsModel):
    level: Literal["TRACE", "DEBUG", "INFO", "SUCCESS", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    log_conversations: bool = False
    metrics: bool = True


class TurnSettings(SettingsModel):
    stop_strategy: Literal["speech_timeout", "smart_turn"] = "speech_timeout"
    speech_timeout_secs: Annotated[Positive, Field(le=5)] = 0.6


class HistorySettings(SettingsModel):
    max_messages: Annotated[int, Field(ge=2, le=200)] = 24
    max_characters: Annotated[int, Field(ge=1024, le=1000000)] = 24000
    # Player turns kept, each with its replies and tool calls. None = no limit.
    max_user_turns: Annotated[int, Field(ge=1, le=100)] | None = None
    # Forget the conversation after this long without a player turn. None = never.
    idle_reset_secs: Positive | None = None


class RuntimeSettings(SettingsModel):
    language_change_timeout_secs: Annotated[Positive, Field(le=300)] = 120.0
    # Local cabinets stay available indefinitely. Browser sessions release idle models.
    webrtc_idle_timeout_secs: Positive | None = 300.0
    heartbeat_timeout_secs: Annotated[Positive, Field(ge=5)] = 90.0
    setup_timeout_secs: Positive = 30.0
    start_timeout_secs: Positive = 30.0


class ArcadeToolSettings(SettingsModel):
    # Actions on the SeaWolf Unity client (launch a game, volume). Needs that client.
    tools_enabled: bool = False
    command_timeout_secs: Annotated[Positive, Field(le=30)] = 4.0


class PlayerContextSettings(SettingsModel):
    enabled: bool = True
    voice_language_requests: bool = True
    language_request_timeout_secs: Annotated[Positive, Field(le=900)] = 360.0


class GameFacts(SettingsModel):
    title: Annotated[str, Field(min_length=1, max_length=80)]
    facts: Annotated[str, Field(min_length=1, max_length=6000)]


class BotSettings(SettingsModel):
    language: LanguageSettings = Field(default_factory=LanguageSettings)
    audio: AudioSettings = Field(default_factory=AudioSettings)
    vad: VADSettings = Field(default_factory=VADSettings)
    whisper: WhisperSettings
    ollama: OllamaSettings
    kokoro: KokoroSettings
    wake: WakeSettings = Field(default_factory=WakeSettings)
    logging: LoggingSettings = Field(default_factory=LoggingSettings)
    turns: TurnSettings = Field(default_factory=TurnSettings)
    history: HistorySettings = Field(default_factory=HistorySettings)
    runtime: RuntimeSettings = Field(default_factory=RuntimeSettings)
    arcade: ArcadeToolSettings = Field(default_factory=ArcadeToolSettings)
    player_context: PlayerContextSettings = Field(default_factory=PlayerContextSettings)
    game_knowledge: dict[GameId, GameFacts] = Field(default_factory=dict)

    @field_validator("game_knowledge")
    @classmethod
    def complete_catalog(cls, value):
        if value and set(value) != {
            "sea_wolf_classic", "sea_wolf_reborn", "sea_wolf_escape", "sea_wolf_hunt"
        }:
            raise ValueError("game_knowledge must contain all four catalog IDs")
        return value

    @model_validator(mode="before")
    @classmethod
    def migrate_language_fields(cls, values):
        if isinstance(values, dict):
            moved = {
                "whisper": {"language", "initial_prompt"},
                "kokoro": {"voice", "language"},
            }
            legacy = [
                f"{section}.{key}"
                for section, keys in moved.items()
                if isinstance(values.get(section), dict)
                for key in keys
                if key in values[section]
            ]
            if legacy:
                raise ValueError(
                    f"Move {', '.join(sorted(legacy))} to language.default and "
                    "language.profiles.en/fr (tts_voice, tts_language, stt_initial_prompt); "
                    "Whisper language is selected by the en/fr profile"
                )
        return values

    @model_validator(mode="after")
    def watchdog_covers_generation(self):
        if self.runtime.heartbeat_timeout_secs < self.ollama.turn_timeout_secs + 5:
            raise ValueError(
                "runtime.heartbeat_timeout_secs must exceed ollama.turn_timeout_secs by at least 5 seconds"
            )
        return self


def load_config(path: Path | None = None) -> dict[str, Any]:
    """Load YAML plus documented environment overrides, with field-specific errors."""
    path = path or Path(os.getenv("PIXELPILOT_CONFIG", str(CONFIG_PATH)))
    try:
        with path.open(encoding="utf-8") as config_file:
            config = yaml.safe_load(config_file)
    except (OSError, yaml.YAMLError) as error:
        raise ValueError(f"Cannot read configuration {path}: {error}") from error
    if not isinstance(config, dict):
        raise ValueError(f"{path} must contain a YAML mapping.")
    try:
        validated = BotSettings.model_validate(config).model_dump()
        profile = os.getenv("PIXELPILOT_PROFILE", "standard")
        if profile == "compact":
            validated["whisper"].update(model="base", device="cpu", compute_type="int8")
            validated["turns"]["stop_strategy"] = "speech_timeout"
        elif profile != "standard":
            raise ValueError("PIXELPILOT_PROFILE must be standard or compact")
        if "OLLAMA_BASE_URL" in os.environ:
            validated["ollama"]["host"] = os.environ["OLLAMA_BASE_URL"]
        if "LOG_LEVEL" in os.environ:
            validated["logging"]["level"] = os.environ["LOG_LEVEL"].upper()
        effective = BotSettings.model_validate(validated).model_dump()
        if effective["game_knowledge"]:
            facts = "\n\n".join(
                f"{game['title']}\n{game['facts']}"
                for game in effective["game_knowledge"].values()
            )
            effective["ollama"]["system_instruction"] += "\n\nGAME REFERENCE FACTS\n" + facts
        return effective
    except ValidationError as error:
        details = "; ".join(
            f"{'.'.join(map(str, item['loc']))}: {item['msg']}"
            for item in error.errors(include_input=False)
        )
        raise ValueError(f"Invalid configuration {path}: {details}") from error
