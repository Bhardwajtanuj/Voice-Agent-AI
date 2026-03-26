"""
scripts/seed_db.py

Populates the database with test doctors, slots, and a couple of patients.
Run once after migrations: python scripts/seed_db.py
"""

import asyncio
from datetime import datetime, timedelta
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from backend.db import engine, Base, Doctor, DoctorSlot, Patient, SessionLocal


DOCTORS = [
    {"name": "Dr. Meena Iyer", "specialty": "cardiology"},
    {"name": "Dr. Arjun Sharma", "specialty": "neurology"},
    {"name": "Dr. Priya Nair", "specialty": "dermatology"},
    {"name": "Dr. Suresh Babu", "specialty": "general medicine"},
    {"name": "Dr. Kavitha Rajan", "specialty": "orthopaedics"},
]

PATIENTS = [
    {
        "phone": "+919876543210",
        "name": "Rajan Pillai",
        "language": "ta",
        "notes": "Prefers morning slots.",
    },
    {
        "phone": "+919876543211",
        "name": "Anita Verma",
        "language": "hi",
        "notes": None,
    },
    {
        "phone": "+919876543212",
        "name": "James D'Souza",
        "language": "en",
        "notes": "Hard of hearing — speak clearly.",
    },
]


def generate_slots(doctor_id, days_ahead: int = 14):
    """Generate 30-minute morning and afternoon slots for the next 14 days."""
    slots = []
    base = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    for day_offset in range(1, days_ahead + 1):
        date = base + timedelta(days=day_offset)
        # Skip Sundays (weekday 6)
        if date.weekday() == 6:
            continue
        for hour in [9, 9, 10, 10, 11, 14, 14, 15, 15, 16]:  # rough slot hours
            start = date.replace(hour=hour, minute=0 if slots else 30)
            # Alternate 0 and 30 minute marks
            minute = 0 if len(slots) % 2 == 0 else 30
            start = date.replace(hour=hour, minute=minute)
            end = start + timedelta(minutes=30)
            slots.append(
                DoctorSlot(
                    doctor_id=doctor_id,
                    start_time=start,
                    end_time=end,
                    is_available=True,
                )
            )
    return slots


async def seed():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with SessionLocal() as db:
        # Doctors
        doctor_objs = []
        for d in DOCTORS:
            doc = Doctor(name=d["name"], specialty=d["specialty"], available=True)
            db.add(doc)
            doctor_objs.append(doc)
        await db.flush()

        # Slots
        for doc in doctor_objs:
            for slot in generate_slots(doc.id):
                db.add(slot)

        # Patients
        for p in PATIENTS:
            patient = Patient(
                phone=p["phone"],
                name=p["name"],
                language=p["language"],
                notes=p["notes"],
            )
            db.add(patient)

        await db.commit()
        print(f"Seeded {len(doctor_objs)} doctors and {len(PATIENTS)} patients.")
        print("Slot generation complete.")


if __name__ == "__main__":
    asyncio.run(seed())
