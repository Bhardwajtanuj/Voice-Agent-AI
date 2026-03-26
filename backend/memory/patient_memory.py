"""
backend/memory/patient_memory.py

Reads long-term patient context from Postgres and builds the system prompt injection.
Also persists session summaries at call end.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional
from uuid import UUID

import structlog
from sqlalchemy import select, desc
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db import Patient, Appointment, Doctor, SessionSummary

log = structlog.get_logger()


async def get_patient_context_block(patient_id: UUID, db: AsyncSession) -> str:
    """
    Returns a compact text block for the system prompt.
    Example:
        Patient: Rajan Pillai | Language: Tamil | Last visit: 2025-01-12 (Dr. Sharma, neurology)
        Upcoming: 2025-03-20 10:00 with Dr. Priya (dermatology)
        Note: Prefers morning slots.
    """
    patient = await db.get(Patient, patient_id)
    if not patient:
        return ""

    lines = [f"Patient: {patient.name} | Language: {patient.language}"]

    # Most recent past appointment
    past_q = (
        select(Appointment, Doctor)
        .join(Doctor, Appointment.doctor_id == Doctor.id)
        .where(
            Appointment.patient_id == patient_id,
            Appointment.end_time < datetime.utcnow(),
            Appointment.status.in_(["confirmed", "completed"]),
        )
        .order_by(desc(Appointment.start_time))
        .limit(1)
    )
    past_result = await db.execute(past_q)
    past_row = past_result.first()
    if past_row:
        appt, doc = past_row
        lines.append(
            f"Last visit: {appt.start_time.strftime('%Y-%m-%d')} "
            f"({doc.name}, {doc.specialty})"
        )

    # Next upcoming appointment
    upcoming_q = (
        select(Appointment, Doctor)
        .join(Doctor, Appointment.doctor_id == Doctor.id)
        .where(
            Appointment.patient_id == patient_id,
            Appointment.start_time > datetime.utcnow(),
            Appointment.status == "confirmed",
        )
        .order_by(Appointment.start_time)
        .limit(1)
    )
    upcoming_result = await db.execute(upcoming_q)
    upcoming_row = upcoming_result.first()
    if upcoming_row:
        appt, doc = upcoming_row
        lines.append(
            f"Upcoming: {appt.start_time.strftime('%Y-%m-%d %H:%M')} "
            f"with {doc.name} ({doc.specialty})"
        )

    if patient.notes:
        lines.append(f"Note: {patient.notes}")

    return "\n".join(lines)


async def lookup_patient_by_phone(phone: str, db: AsyncSession) -> Optional[Patient]:
    result = await db.execute(select(Patient).where(Patient.phone == phone))
    return result.scalar_one_or_none()


async def save_session_summary(
    patient_id: UUID,
    session_id: str,
    summary: str,
    language: str,
    outcome: str,
    db: AsyncSession,
) -> None:
    record = SessionSummary(
        patient_id=patient_id,
        session_id=session_id,
        summary=summary,
        language_used=language,
        outcome=outcome,
    )
    db.add(record)
    await db.commit()


async def update_language_preference(patient_id: UUID, language: str, db: AsyncSession) -> None:
    patient = await db.get(Patient, patient_id)
    if patient and patient.language != language:
        patient.language = language
        await db.commit()
