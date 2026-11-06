"""Synthetic two-speaker diagnostic; does not record a microphone or model a real room.

Run: HF_HUB_OFFLINE=1 uv run --extra isolation verify_noisy_speech.py
Requires cached Kokoro, Whisper base and VoxLock weights. Outputs to .speech-eval/.
The reference belongs to a synthetic voice and must not be used to enroll a real player.
"""

import asyncio
import gc
import json
import re
import time
import wave

import numpy as np
import soxr
from faster_whisper import WhisperModel
from pipecat.services.kokoro.tts import KokoroTTSService
from voxlock.core import REVISION

from pixelpilot.audio_filters import build_input_filter
from pixelpilot.settings import BOT_DIR, load_config
from pixelpilot.voice_pipeline import _load_in_thread

OUT = BOT_DIR / ".speech-eval"
TEXT = "Bonjour Sea Wolf. Je voudrais jouer à Sea Wolf Reborn. Explique les commandes et comment commencer la partie."


def save(path, samples):
    pcm = (np.clip(samples, -1, 1) * 32767).astype(np.int16).tobytes()
    with wave.open(str(path), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(16000)
        audio.writeframes(pcm)


def wer(reference, hypothesis):
    reference = re.findall(r"\w+", reference.lower())
    hypothesis = re.findall(r"\w+", hypothesis.lower())
    previous = list(range(len(hypothesis) + 1))
    for index, word in enumerate(reference, 1):
        current = [index]
        for other_index, other_word in enumerate(hypothesis, 1):
            current.append(
                min(
                    previous[other_index] + 1,
                    current[-1] + 1,
                    previous[other_index - 1] + (word != other_word),
                )
            )
        previous = current
    return {
        "word_errors": previous[-1],
        "reference_words": len(reference),
        "word_error_rate": round(previous[-1] / len(reference), 3),
    }


async def synthesize_inputs():
    tts = await _load_in_thread(
        lambda: KokoroTTSService(
            settings=KokoroTTSService.Settings(voice="ff_siwis", language="fr-FR", speed=1.0)
        )
    )
    try:

        def speech(text, voice, language):
            samples, rate = tts._kokoro.create(text, voice=voice, lang=language)
            return soxr.resample(samples, rate, 16000).astype(np.float32)

        reference = await asyncio.to_thread(
            speech,
            "Bonjour. Je suis le joueur devant la borne d'arcade. Voici un échantillon clair de ma voix.",
            "ff_siwis",
            "fr-fr",
        )
        target = await asyncio.to_thread(speech, TEXT, "ff_siwis", "fr-fr")
        other = await asyncio.to_thread(
            speech,
            "We are talking behind the player. This conversation is not for the arcade assistant. We are discussing our weekend plans and the next train home.",
            "bm_george",
            "en-gb",
        )
        return reference, target, other
    finally:
        await tts.cleanup()


async def main():
    OUT.mkdir(exist_ok=True)
    reference, target, other = await synthesize_inputs()
    gc.collect()

    target = np.pad(target, (16000, 16000))
    other = np.resize(other, len(target))
    other *= np.sqrt(np.mean(target * target)) / np.sqrt(np.mean(other * other))
    factor = 0.9 / max(float(np.max(np.abs(target + other))), 0.9)
    target *= factor
    other *= factor
    mixture = target + other
    save(OUT / "synthetic-player-reference.wav", reference)
    save(OUT / "synthetic-clean.wav", target)
    save(OUT / "synthetic-crowd-mix.wav", mixture)

    config = load_config()
    config["audio"].update(
        input_filter="voxlock",
        speaker_sample=str(OUT / "synthetic-player-reference.wav"),
        isolation_model_dir=None,
        isolation_chunk_ms=80,
        isolation_threads=2,
    )
    selected = build_input_filter(config["audio"], "webrtc")
    assert selected is not None
    began = time.perf_counter()
    await selected.start(16000)
    load_seconds = time.perf_counter() - began
    pcm = (mixture * 32767).astype(np.int16).tobytes() + bytes(16000)
    pcm += bytes(-len(pcm) % 640)
    began = time.perf_counter()
    try:
        parts = []
        for start in range(0, len(pcm), 640):
            parts.append(await selected.filter(pcm[start : start + 640]))
        filtered = np.frombuffer(b"".join(parts), dtype=np.int16).astype(np.float32) / 32768
        seconds = time.perf_counter() - began
    finally:
        await selected.stop()
    filtered = filtered[: len(mixture)]
    assert np.isfinite(filtered).all() and len(filtered) > len(mixture) * 0.9
    save(OUT / "synthetic-isolated.wav", filtered)

    model = await asyncio.to_thread(
        WhisperModel, "base", device="cpu", compute_type="int8", cpu_threads=2
    )

    def transcribe(samples):
        segments, _ = model.transcribe(samples, language="fr", beam_size=5)
        return " ".join(segment.text.strip() for segment in segments)

    transcripts = {}
    for name, samples in (("clean", target), ("mixed", mixture), ("isolated", filtered)):
        text = await asyncio.to_thread(transcribe, samples)
        transcripts[name] = {"text": text, **wer(TEXT, text)}
    results = {
        "scope": "One synthetic French target plus English interferer at equal RMS; no room reverberation, physical mic, or real crowd",
        "voxlock_version": "1.2.0",
        "model_revision": REVISION,
        "precision": "int8",
        "threads": 2,
        "reference_seconds": round(len(reference) / 16000, 3),
        "mixture_seconds": round(len(mixture) / 16000, 3),
        "filter_input_seconds": round(len(pcm) / 32000, 3),
        "model_start_seconds": round(load_seconds, 3),
        "filter_processing_seconds": round(seconds, 3),
        "filter_real_time_factor": round(seconds / (len(pcm) / 32000), 3),
        "whisper_model": "base",
        "forced_language": "fr",
        "transcripts": transcripts,
    }
    (OUT / "results.json").write_text(json.dumps(results, indent=2, ensure_ascii=False))
    print(json.dumps(results, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
