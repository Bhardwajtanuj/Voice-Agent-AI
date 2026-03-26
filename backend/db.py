"""
backend/db.py

SQLAlchemy async engine + ORM models.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import (
    Boolean, Column, DateTime, Enum, ForeignKey,
    Index, Integer, String, Text, UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, relationship

from backend.config import settings

engine = create_async_engine(settings.database_url, pool_size=10, max_overflow=20)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


class Base(DeclarativeBase):
    pass


class Patient(Base):
    __tablename__ = "patients"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    phone = Column(String(20), unique=True, nullable=False, index=True)
    name = Column(String(200))
    language = Column(String(5), default="en")  # stored preference
    comm_preference = Column(String(10), default="call")  # call | sms
    notes = Column(Text)
    created_at = Column(DateTime, default=datetime.utcnow)

    appointments = relationship("Appointment", back_populates="patient")
    session_summaries = relationship("SessionSummary", back_populates="patient")


class Doctor(Base):
    __tablename__ = "doctors"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = Column(String(200), nullable=False)
    specialty = Column(String(100))
    available = Column(Boolean, default=True)

    appointments = relationship("Appointment", back_populates="doctor")
    slots = relationship("DoctorSlot", back_populates="doctor")


class DoctorSlot(Base):
    """Available time slots per doctor (recurring or one-off)."""
    __tablename__ = "doctor_slots"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    doctor_id = Column(UUID(as_uuid=True), ForeignKey("doctors.id"), nullable=False)
    start_time = Column(DateTime, nullable=False)
    end_time = Column(DateTime, nullable=False)
    is_available = Column(Boolean, default=True)

    doctor = relationship("Doctor", back_populates="slots")


class Appointment(Base):
    __tablename__ = "appointments"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    patient_id = Column(UUID(as_uuid=True), ForeignKey("patients.id"), nullable=False)
    doctor_id = Column(UUID(as_uuid=True), ForeignKey("doctors.id"), nullable=False)
    start_time = Column(DateTime, nullable=False)
    end_time = Column(DateTime, nullable=False)
    status = Column(
        Enum("confirmed", "cancelled", "rescheduled", "completed", name="appt_status"),
        default="confirmed",
    )
    reason = Column(String(500))
    created_at = Column(DateTime, default=datetime.utcnow)

    patient = relationship("Patient", back_populates="appointments")
    doctor = relationship("Doctor", back_populates="appointments")

    __table_args__ = (
        # Prevents double-booking at DB level
        UniqueConstraint(
            "doctor_id", "start_time",
            name="uq_doctor_slot",
        ),
    )


class SessionSummary(Base):
    """Written at end of each call."""
    __tablename__ = "session_summaries"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    patient_id = Column(UUID(as_uuid=True), ForeignKey("patients.id"), nullable=False)
    session_id = Column(String(100), nullable=False)
    summary = Column(Text)
    language_used = Column(String(5))
    outcome = Column(String(50))  # booked | rescheduled | cancelled | no_action
    created_at = Column(DateTime, default=datetime.utcnow)

    patient = relationship("Patient", back_populates="session_summaries")


class Campaign(Base):
    __tablename__ = "campaigns"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = Column(String(200), nullable=False)
    campaign_type = Column(String(50))  # reminder | follow_up | general
    script_template = Column(Text)
    scheduled_at = Column(DateTime)
    status = Column(String(20), default="pending")  # pending | running | done
    created_at = Column(DateTime, default=datetime.utcnow)

    calls = relationship("CampaignCall", back_populates="campaign")


class CampaignCall(Base):
    __tablename__ = "campaign_calls"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    campaign_id = Column(UUID(as_uuid=True), ForeignKey("campaigns.id"), nullable=False)
    patient_id = Column(UUID(as_uuid=True), ForeignKey("patients.id"), nullable=False)
    status = Column(String(20), default="pending")  # pending | calling | confirmed | rescheduled | declined | no_answer | voicemail
    call_sid = Column(String(100))
    attempted_at = Column(DateTime)
    outcome_at = Column(DateTime)

    campaign = relationship("Campaign", back_populates="calls")


class CallMetric(Base):
    """Latency telemetry per call."""
    __tablename__ = "call_metrics"

    id = Column(Integer, primary_key=True, autoincrement=True)
    call_sid = Column(String(100), index=True)
    session_id = Column(String(100))
    stt_latency_ms = Column(Integer)
    llm_first_token_ms = Column(Integer)
    tts_first_chunk_ms = Column(Integer)
    total_latency_ms = Column(Integer)
    language = Column(String(5))
    created_at = Column(DateTime, default=datetime.utcnow)


async def init_db():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


async def close_db():
    await engine.dispose()
