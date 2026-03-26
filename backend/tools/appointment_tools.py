"""
backend/tools/appointment_tools.py

Callable tools the agent can invoke via OpenAI function-calling.
All scheduling logic lives here. The agent never guesses slot availability
from conversation context — it always calls these functions.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Optional
from uuid import UUID

import structlog
from sqlalchemy import select, and_, func
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db import Appointment, Doctor, DoctorSlot, Patient, SessionLocal
from backend.cache import acquire_slot_lock, release_slot_lock

log = structlog.get_logger()

# ── Tool definitions (fed to OpenAI) ──────────────────────────────────────

TOOL_DEFINITIONS = [
    {
        "type": "function",
        "function": {
            "name": "check_availability",
            "description": (
                "Check available appointment slots for a doctor or specialty. "
                "Always call this before offering any slots to the patient."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "specialty": {
                        "type": "string",
                        "description": "Medical specialty e.g. cardiology, dermatology",
                    },
                    "doctor_name": {
                        "type": "string",
                        "description": "Specific doctor name if patient requested one",
                    },
                    "preferred_date": {
                        "type": "string",
                        "description": "ISO date YYYY-MM-DD or natural e.g. 'tomorrow'",
                    },
                    "preferred_time_of_day": {
                        "type": "string",
                        "enum": ["morning", "afternoon", "evening", "any"],
                    },
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "book_appointment",
            "description": "Book a confirmed appointment slot. Only call after patient confirms.",
            "parameters": {
                "type": "object",
                "properties": {
                    "patient_id": {"type": "string"},
                    "doctor_id": {"type": "string"},
                    "slot_start": {"type": "string", "description": "ISO datetime"},
                    "slot_end": {"type": "string", "description": "ISO datetime"},
                    "reason": {"type": "string"},
                },
                "required": ["patient_id", "doctor_id", "slot_start", "slot_end"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "reschedule_appointment",
            "description": "Reschedule an existing appointment to a new slot.",
            "parameters": {
                "type": "object",
                "properties": {
                    "appointment_id": {"type": "string"},
                    "new_slot_start": {"type": "string"},
                    "new_slot_end": {"type": "string"},
                },
                "required": ["appointment_id", "new_slot_start", "new_slot_end"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "cancel_appointment",
            "description": "Cancel an existing appointment.",
            "parameters": {
                "type": "object",
                "properties": {
                    "appointment_id": {"type": "string"},
                    "reason": {"type": "string"},
                },
                "required": ["appointment_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_patient_appointments",
            "description": "List upcoming or recent appointments for the patient.",
            "parameters": {
                "type": "object",
                "properties": {
                    "patient_id": {"type": "string"},
                    "include_past": {"type": "boolean", "default": False},
                },
                "required": ["patient_id"],
            },
        },
    },
]


# ── Tool handlers ──────────────────────────────────────────────────────────

async def check_availability(
    specialty: Optional[str] = None,
    doctor_name: Optional[str] = None,
    preferred_date: Optional[str] = None,
    preferred_time_of_day: str = "any",
) -> dict:
    async with SessionLocal() as db:
        # Resolve date
        if preferred_date in (None, "", "any"):
            base_date = datetime.utcnow().date()
        elif preferred_date == "tomorrow":
            base_date = (datetime.utcnow() + timedelta(days=1)).date()
        else:
            try:
                base_date = datetime.fromisoformat(preferred_date).date()
            except ValueError:
                base_date = datetime.utcnow().date()

        start_range = datetime.combine(base_date, datetime.min.time())
        end_range = start_range + timedelta(days=7)  # look a week ahead

        # Time-of-day filter
        hour_ranges = {
            "morning": (8, 12),
            "afternoon": (12, 17),
            "evening": (17, 20),
            "any": (0, 24),
        }
        h_start, h_end = hour_ranges.get(preferred_time_of_day, (0, 24))

        # Build doctor filter
        doctor_q = select(Doctor).where(Doctor.available == True)
        if specialty:
            doctor_q = doctor_q.where(
                func.lower(Doctor.specialty).contains(specialty.lower())
            )
        if doctor_name:
            doctor_q = doctor_q.where(
                func.lower(Doctor.name).contains(doctor_name.lower())
            )
        doctors = (await db.execute(doctor_q)).scalars().all()

        if not doctors:
            return {"available": False, "message": "No doctors found matching criteria"}

        slots_found = []
        for doctor in doctors:
            slot_q = (
                select(DoctorSlot)
                .where(
                    DoctorSlot.doctor_id == doctor.id,
                    DoctorSlot.is_available == True,
                    DoctorSlot.start_time >= start_range,
                    DoctorSlot.start_time < end_range,
                    func.extract("hour", DoctorSlot.start_time) >= h_start,
                    func.extract("hour", DoctorSlot.start_time) < h_end,
                )
                .order_by(DoctorSlot.start_time)
                .limit(3)
            )
            raw_slots = (await db.execute(slot_q)).scalars().all()

            for slot in raw_slots:
                # Double-check no confirmed booking exists
                conflict_q = select(func.count()).where(
                    and_(
                        Appointment.doctor_id == doctor.id,
                        Appointment.start_time < slot.end_time,
                        Appointment.end_time > slot.start_time,
                        Appointment.status.in_(["confirmed"]),
                    )
                )
                count = (await db.execute(conflict_q)).scalar_one()
                if count == 0:
                    slots_found.append({
                        "doctor_id": str(doctor.id),
                        "doctor_name": doctor.name,
                        "specialty": doctor.specialty,
                        "slot_start": slot.start_time.isoformat(),
                        "slot_end": slot.end_time.isoformat(),
                    })

            if len(slots_found) >= 3:
                break

        if not slots_found:
            return {
                "available": False,
                "message": "No slots found in the requested window. Try a different date or time.",
            }

        return {"available": True, "slots": slots_found[:3]}


async def book_appointment(
    patient_id: str,
    doctor_id: str,
    slot_start: str,
    slot_end: str,
    reason: str = "",
) -> dict:
    # Acquire distributed lock to prevent race
    locked = await acquire_slot_lock(doctor_id, slot_start, ttl_ms=8000)
    if not locked:
        return {"success": False, "error": "slot_locked", "message": "Someone else is booking this slot. Please try another."}

    try:
        async with SessionLocal() as db:
            # Final conflict check
            start = datetime.fromisoformat(slot_start)
            end = datetime.fromisoformat(slot_end)

            conflict_q = select(func.count()).where(
                and_(
                    Appointment.doctor_id == UUID(doctor_id),
                    Appointment.start_time < end,
                    Appointment.end_time > start,
                    Appointment.status == "confirmed",
                )
            )
            conflicts = (await db.execute(conflict_q)).scalar_one()
            if conflicts > 0:
                return {
                    "success": False,
                    "error": "conflict",
                    "message": "That slot was just taken. Let me find you another.",
                }

            appt = Appointment(
                patient_id=UUID(patient_id),
                doctor_id=UUID(doctor_id),
                start_time=start,
                end_time=end,
                status="confirmed",
                reason=reason,
            )
            db.add(appt)

            # Mark slot as unavailable
            slot_q = select(DoctorSlot).where(
                DoctorSlot.doctor_id == UUID(doctor_id),
                DoctorSlot.start_time == start,
            )
            slot = (await db.execute(slot_q)).scalar_one_or_none()
            if slot:
                slot.is_available = False

            await db.commit()
            await db.refresh(appt)

            return {
                "success": True,
                "appointment_id": str(appt.id),
                "slot_start": slot_start,
                "slot_end": slot_end,
            }
    finally:
        await release_slot_lock(doctor_id, slot_start)


async def reschedule_appointment(
    appointment_id: str,
    new_slot_start: str,
    new_slot_end: str,
) -> dict:
    async with SessionLocal() as db:
        appt = await db.get(Appointment, UUID(appointment_id))
        if not appt:
            return {"success": False, "error": "Appointment not found"}

        new_start = datetime.fromisoformat(new_slot_start)
        new_end = datetime.fromisoformat(new_slot_end)

        # Check new slot
        conflict_q = select(func.count()).where(
            and_(
                Appointment.doctor_id == appt.doctor_id,
                Appointment.id != appt.id,
                Appointment.start_time < new_end,
                Appointment.end_time > new_start,
                Appointment.status == "confirmed",
            )
        )
        conflicts = (await db.execute(conflict_q)).scalar_one()
        if conflicts > 0:
            return {"success": False, "error": "conflict", "message": "New slot is not available."}

        # Free old slot
        old_slot_q = select(DoctorSlot).where(
            DoctorSlot.doctor_id == appt.doctor_id,
            DoctorSlot.start_time == appt.start_time,
        )
        old_slot = (await db.execute(old_slot_q)).scalar_one_or_none()
        if old_slot:
            old_slot.is_available = True

        appt.start_time = new_start
        appt.end_time = new_end
        appt.status = "rescheduled"

        # Mark new slot unavailable
        new_slot_q = select(DoctorSlot).where(
            DoctorSlot.doctor_id == appt.doctor_id,
            DoctorSlot.start_time == new_start,
        )
        new_slot = (await db.execute(new_slot_q)).scalar_one_or_none()
        if new_slot:
            new_slot.is_available = False

        await db.commit()
        return {"success": True, "appointment_id": appointment_id, "new_slot_start": new_slot_start}


async def cancel_appointment(appointment_id: str, reason: str = "") -> dict:
    async with SessionLocal() as db:
        appt = await db.get(Appointment, UUID(appointment_id))
        if not appt:
            return {"success": False, "error": "Appointment not found"}

        appt.status = "cancelled"

        # Free the slot
        slot_q = select(DoctorSlot).where(
            DoctorSlot.doctor_id == appt.doctor_id,
            DoctorSlot.start_time == appt.start_time,
        )
        slot = (await db.execute(slot_q)).scalar_one_or_none()
        if slot:
            slot.is_available = True

        await db.commit()
        return {"success": True, "appointment_id": appointment_id}


async def get_patient_appointments(patient_id: str, include_past: bool = False) -> dict:
    async with SessionLocal() as db:
        q = (
            select(Appointment, Doctor)
            .join(Doctor, Appointment.doctor_id == Doctor.id)
            .where(Appointment.patient_id == UUID(patient_id))
        )
        if not include_past:
            q = q.where(Appointment.start_time > datetime.utcnow())
        q = q.order_by(Appointment.start_time).limit(5)

        rows = (await db.execute(q)).all()
        results = []
        for appt, doc in rows:
            results.append({
                "appointment_id": str(appt.id),
                "doctor_name": doc.name,
                "specialty": doc.specialty,
                "start_time": appt.start_time.isoformat(),
                "status": appt.status,
            })

        return {"appointments": results}


# ── Dispatcher ─────────────────────────────────────────────────────────────

TOOL_HANDLERS = {
    "check_availability": check_availability,
    "book_appointment": book_appointment,
    "reschedule_appointment": reschedule_appointment,
    "cancel_appointment": cancel_appointment,
    "get_patient_appointments": get_patient_appointments,
}


async def dispatch_tool(name: str, arguments: str | dict) -> str:
    if isinstance(arguments, str):
        args = json.loads(arguments)
    else:
        args = arguments

    handler = TOOL_HANDLERS.get(name)
    if not handler:
        return json.dumps({"error": f"Unknown tool: {name}"})

    try:
        result = await handler(**args)
        return json.dumps(result)
    except Exception as exc:
        log.exception("tool_error", tool=name, error=str(exc))
        return json.dumps({"error": str(exc)})
