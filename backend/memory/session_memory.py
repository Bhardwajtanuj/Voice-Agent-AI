"""
backend/memory/session_memory.py

Manages the full session state in Redis.
Handles conversation history capping + summarisation to control prompt length.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field, asdict
from typing import Any, Optional

import structlog

from backend.cache import get_session, set_session, delete_session
from backend.config import settings

log = structlog.get_logger()


@dataclass
class PendingConfirmation:
    action: str          # book | reschedule | cancel
    doctor_name: str
    doctor_id: str
    slot_start: str      # ISO format
    slot_end: str
    old_appointment_id: Optional[str] = None


@dataclass
class SessionState:
    session_id: str
    call_sid: str
    patient_id: Optional[str] = None
    patient_name: Optional[str] = None
    language: str = "en"
    current_intent: Optional[str] = None
    pending_confirmation: Optional[dict] = None
    collected_slots: dict = field(default_factory=dict)
    conversation_history: list = field(default_factory=list)
    prior_summary: Optional[str] = None
    is_outbound: bool = False
    campaign_id: Optional[str] = None
    created_at: float = field(default_factory=time.time)
    last_active: float = field(default_factory=time.time)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "SessionState":
        return cls(**d)

    def add_turn(self, role: str, content: str) -> None:
        self.conversation_history.append({"role": role, "content": content})
        self.last_active = time.time()

        # Cap at max_turns; summarise the overflow
        max_turns = settings.max_conversation_turns
        if len(self.conversation_history) > max_turns:
            overflow = self.conversation_history[:max_turns // 2]
            self.conversation_history = self.conversation_history[max_turns // 2:]
            # Simple extractive summary — a proper LLM summary could go here
            summary_lines = [f"{t['role']}: {t['content'][:100]}" for t in overflow]
            self.prior_summary = (self.prior_summary or "") + "\n".join(summary_lines)

    def build_prompt_context(self) -> str:
        """Compact string injected into the system prompt."""
        parts = []
        if self.patient_name:
            parts.append(f"Patient: {self.patient_name}")
        if self.prior_summary:
            parts.append(f"Earlier in this call: {self.prior_summary}")
        if self.collected_slots:
            slots_str = ", ".join(f"{k}={v}" for k, v in self.collected_slots.items())
            parts.append(f"Already collected: {slots_str}")
        if self.pending_confirmation:
            pc = self.pending_confirmation
            parts.append(
                f"AWAITING CONFIRMATION: {pc.get('action')} with {pc.get('doctor_name')} at {pc.get('slot_start')}"
            )
        return "\n".join(parts)


class SessionMemory:
    """Thin async wrapper around Redis session store."""

    async def create(self, call_sid: str, is_outbound: bool = False, campaign_id: str = None) -> SessionState:
        session = SessionState(
            session_id=str(uuid.uuid4()),
            call_sid=call_sid,
            is_outbound=is_outbound,
            campaign_id=campaign_id,
        )
        await set_session(session.session_id, session.to_dict())
        return session

    async def load(self, session_id: str) -> Optional[SessionState]:
        data = await get_session(session_id)
        if not data:
            return None
        return SessionState.from_dict(data)

    async def save(self, session: SessionState) -> None:
        await set_session(session.session_id, session.to_dict())

    async def delete(self, session_id: str) -> None:
        await delete_session(session_id)
