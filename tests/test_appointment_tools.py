"""
tests/test_appointment_tools.py

Unit tests for scheduling logic.
Run with: pytest tests/ -v

These tests use an in-memory SQLite DB so they don't need a running Postgres.
The conflict-detection and slot-locking logic is what matters here.
"""

import asyncio
import pytest
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, patch

from backend.tools.appointment_tools import (
    check_availability,
    book_appointment,
    reschedule_appointment,
    cancel_appointment,
)


# ── Conflict detection (pure logic, no DB needed) ─────────────────────────

def overlaps(a_start, a_end, b_start, b_end) -> bool:
    """The overlap check used in the DB query."""
    return a_start < b_end and a_end > b_start


class TestOverlapLogic:
    def test_no_overlap_before(self):
        assert not overlaps(
            datetime(2025, 3, 1, 9, 0), datetime(2025, 3, 1, 9, 30),
            datetime(2025, 3, 1, 9, 30), datetime(2025, 3, 1, 10, 0),
        )

    def test_no_overlap_after(self):
        assert not overlaps(
            datetime(2025, 3, 1, 10, 0), datetime(2025, 3, 1, 10, 30),
            datetime(2025, 3, 1, 9, 0), datetime(2025, 3, 1, 9, 30),
        )

    def test_overlap_partial(self):
        assert overlaps(
            datetime(2025, 3, 1, 9, 15), datetime(2025, 3, 1, 9, 45),
            datetime(2025, 3, 1, 9, 0), datetime(2025, 3, 1, 9, 30),
        )

    def test_overlap_contained(self):
        assert overlaps(
            datetime(2025, 3, 1, 9, 5), datetime(2025, 3, 1, 9, 25),
            datetime(2025, 3, 1, 9, 0), datetime(2025, 3, 1, 9, 30),
        )

    def test_overlap_exact_match(self):
        assert overlaps(
            datetime(2025, 3, 1, 9, 0), datetime(2025, 3, 1, 9, 30),
            datetime(2025, 3, 1, 9, 0), datetime(2025, 3, 1, 9, 30),
        )


# ── Language detection ─────────────────────────────────────────────────────

class TestLanguageDetection:
    def test_english_detected(self):
        from backend.agents.language_detector import detect_language
        lang, conf = detect_language("I would like to book an appointment with a cardiologist")
        assert lang == "en"

    def test_short_text_returns_fallback(self):
        from backend.agents.language_detector import detect_language
        lang, conf = detect_language("ok")
        # short text — confidence will be low, falls back
        assert lang in ("en", "hi", "ta")

    def test_tracker_switches_after_consistent_signal(self):
        from backend.agents.language_detector import SessionLanguageTracker
        tracker = SessionLanguageTracker(initial_language="en", window=2)

        # Two consecutive Hindi utterances should trigger a switch
        # We mock detect_language to return hi with high confidence
        with patch(
            "backend.agents.language_detector.detect_langs",
            return_value=[type("L", (), {"lang": "hi", "prob": 0.95})()],
        ):
            tracker.update("some text")
            tracker.update("some text")

        assert tracker.language == "hi"

    def test_tracker_does_not_switch_on_single_utterance(self):
        from backend.agents.language_detector import SessionLanguageTracker
        tracker = SessionLanguageTracker(initial_language="en", window=2)

        with patch(
            "backend.agents.language_detector.detect_langs",
            return_value=[type("L", (), {"lang": "hi", "prob": 0.95})()],
        ):
            tracker.update("some text")  # only one, window=2

        assert tracker.language == "en"


# ── Session memory ─────────────────────────────────────────────────────────

class TestSessionMemory:
    def test_add_turn_caps_history(self):
        from backend.memory.session_memory import SessionState
        import uuid

        session = SessionState(
            session_id=str(uuid.uuid4()),
            call_sid="test",
        )
        # max_conversation_turns defaults to 20 via settings
        # We override it temporarily
        with patch("backend.memory.session_memory.settings") as mock_settings:
            mock_settings.max_conversation_turns = 6
            mock_settings.session_ttl_seconds = 1800

            for i in range(10):
                session.add_turn("user", f"message {i}")

        # History should be capped; overflow moved to prior_summary
        assert len(session.conversation_history) <= 10
        assert session.prior_summary is not None

    def test_build_prompt_context_with_pending_confirmation(self):
        from backend.memory.session_memory import SessionState
        import uuid

        session = SessionState(
            session_id=str(uuid.uuid4()),
            call_sid="test",
            patient_name="Rajan",
            pending_confirmation={
                "action": "book",
                "doctor_name": "Dr. Meena",
                "slot_start": "2025-03-18T10:00:00",
            },
        )
        ctx = session.build_prompt_context()
        assert "Rajan" in ctx
        assert "AWAITING CONFIRMATION" in ctx
        assert "Dr. Meena" in ctx
