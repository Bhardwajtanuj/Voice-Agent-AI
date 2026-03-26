"""
backend/agents/language_detector.py

Detects language from transcript text.
Falls back to session/patient preference if confidence is low.
"""

from __future__ import annotations

from typing import Optional

import structlog
from langdetect import detect, detect_langs
from langdetect.lang_detect_exception import LangDetectException

log = structlog.get_logger()

# langdetect uses ISO 639-1 codes; we normalise to our 3-language set
_SUPPORTED = {"en", "hi", "ta"}
_LANGDETECT_MAP = {
    "en": "en",
    "hi": "hi",
    "ta": "ta",
}
_CONFIDENCE_THRESHOLD = 0.85


def detect_language(text: str, fallback: str = "en") -> tuple[str, float]:
    """
    Returns (language_code, confidence). language_code is one of en/hi/ta.
    Falls back to `fallback` if detection is uncertain or language unsupported.
    """
    if not text or len(text.strip()) < 5:
        return fallback, 0.0

    try:
        langs = detect_langs(text)
        for lang_prob in langs:
            code = _LANGDETECT_MAP.get(lang_prob.lang)
            if code and lang_prob.prob >= _CONFIDENCE_THRESHOLD:
                return code, lang_prob.prob
        # Best guess even if below threshold
        best = langs[0]
        mapped = _LANGDETECT_MAP.get(best.lang, fallback)
        return mapped, best.prob
    except LangDetectException:
        return fallback, 0.0


class SessionLanguageTracker:
    """
    Tracks language over the last N utterances.
    Switches session language only when there's a consistent signal.
    """

    def __init__(self, initial_language: str = "en", window: int = 2):
        self.language = initial_language
        self._window = window
        self._recent: list[str] = []

    def update(self, text: str) -> str:
        lang, confidence = detect_language(text, fallback=self.language)
        if confidence >= _CONFIDENCE_THRESHOLD:
            self._recent.append(lang)
            if len(self._recent) > self._window:
                self._recent.pop(0)

            # Switch if all recent detections agree and differ from current
            if len(self._recent) == self._window and len(set(self._recent)) == 1:
                if self._recent[0] != self.language:
                    log.info(
                        "language_switch",
                        old=self.language,
                        new=self._recent[0],
                        confidence=confidence,
                    )
                    self.language = self._recent[0]

        return self.language
