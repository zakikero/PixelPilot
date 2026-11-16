"""French respellings of the English game names, applied only to the text sent to Kokoro.

The French voice reads English names with French rules ("Hunt" becomes "un",
"Escape" "escap"). Each respelling was checked with Kokoro's own French phonemizer
(kokoro_onnx Tokenizer, fr-fr) against the English pronunciation:

    Sea Wolf  sˈiː wˈʊlf   ->  Si Woulf  sˈi wˈulf
    Reborn    ɹᵻbˈɔːɹn     ->  Ribôrne   ʁibˈoːʁn
    Escape    ɪskˈeɪp      ->  Isképe    iskˈep
    Hunt      hˈʌnt        ->  Heunnte   ˈønt

Two other games the agent cites as references:

    Temple Run      tˈɛmpəl ɹˈʌn    ->  Tèmpeul Reunn        tɛmpˈœl ʁˈœn
    Subway Surfers  sˈʌbweɪ sˈɜːfɚz ->  Seub-wé Seur-feurse  sˈœbwˈe sˈœʁfˈœʁs

"Classic" already sounds right (klasˈik). Transcripts and logs keep the real names:
Pipecat applies text transforms only to what it sends to the TTS service.
"""

import re

from .localization import LanguageCode

_RESPELLINGS = [
    (re.compile(r"\bsea[\s-]?wolf\b", re.IGNORECASE), "Si Woulf"),
    (re.compile(r"\breborn\b", re.IGNORECASE), "Ribôrne"),
    (re.compile(r"\bescape\b", re.IGNORECASE), "Isképe"),
    (re.compile(r"\bhunt\b", re.IGNORECASE), "Heunnte"),
    (re.compile(r"\btemple run\b", re.IGNORECASE), "Tèmpeul Reunn"),
    (re.compile(r"\bsubway surfers?\b", re.IGNORECASE), "Seub-wé Seur-feurse"),
]


def respell(text: str) -> str:
    """Rewrite the English game names so the French voice says them in English."""
    for pattern, spelling in _RESPELLINGS:
        text = pattern.sub(spelling, text)
    return text


async def respell_for_tts(text: str, _aggregation_type, *, language: LanguageCode = "fr") -> str:
    """Pipecat text transform (``text_transforms=[("*", respell_for_tts)]``)."""
    return respell(text) if language == "fr" else text
