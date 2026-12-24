"""The voices Hermes may choose among when its owner asks for another one.

Which speech model is used, whose account pays and where it is are the owner's alone, in Hermes's own
configuration (``tts`` in config.yaml). Hermes reads email and web pages, so what it can change here is
one name from a short list, for the model already chosen.
"""

from __future__ import annotations

from typing import Any, Dict, Tuple

from .errors import LanternError

# The better ones, by the model's own grades (hexgrad/Kokoro-82M, VOICES.md).
_KOKORO = {
    "af_heart": "American woman, warm: Kokoro's best voice",
    "af_bella": "American woman, lively: nearly as good",
    "af_nicole": "American woman, soft and close, almost whispering",
    "bf_emma": "British woman: the best of the British voices",
    "bf_isabella": "British woman, lighter",
    "bm_george": "British man, measured",
    "bm_fable": "British man, a storyteller",
    "am_michael": "American man, relaxed",
    "am_fenrir": "American man, energetic",
    "am_puck": "American man, playful",
}
_GROK = {
    "eve": "British woman, energetic and upbeat",
    "leo": "British man, authoritative and strong",
    "ara": "Woman, warm and friendly",
    "rex": "Man, confident and clear",
    "sal": "Smooth and balanced",
}
_MAI = {"Emily": "British woman", "Harry": "British man"}
_EDGE = {
    "en-GB-SoniaNeural": "British woman",
    "en-GB-LibbyNeural": "British woman, brighter",
    "en-GB-RyanNeural": "British man",
    "en-GB-ThomasNeural": "British man, softer",
}


def of(tts: Any) -> Tuple[str, str, Dict[str, str]]:
    """From Hermes's ``tts`` settings: the section its voice is in, the voice now, and the choices."""
    tts = tts if isinstance(tts, dict) else {}
    provider = str(tts.get("provider") or "edge").lower()
    section = tts.get(provider) if isinstance(tts.get(provider), dict) else {}
    now = str(section.get("voice") or "")
    model = str(section.get("model") or "").lower()
    if provider == "edge":
        return provider, now, dict(_EDGE)
    if provider == "openai" and "kokoro" in model:
        return provider, now, dict(_KOKORO)
    if provider == "openai" and "grok-voice" in model:
        return provider, now, dict(_GROK)
    if provider == "openai" and "mai-voice-2.1" in model:
        kind = "MAI-Voice-2.1-Flash" if "flash" in model else "MAI-Voice-2.1"
        return provider, now, {f"en-GB-{name}:{kind}": about for name, about in _MAI.items()}
    raise LanternError("The desk has no list of voices for the speech model in use. Its owner can change the voice in "
                       "Hermes's own configuration.")
