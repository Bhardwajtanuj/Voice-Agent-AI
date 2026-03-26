"""
backend/telephony/call_status.py

Twilio status callback handlers.
These are POST endpoints Twilio hits to report call outcomes
and answering machine detection (AMD) results for outbound campaigns.

Add these routes to twilio_handler.py router, or import this router in main.py.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

import structlog
from fastapi import APIRouter, Form
from sqlalchemy import select

from backend.db import SessionLocal, CampaignCall

log = structlog.get_logger()
router = APIRouter()


@router.post("/call_status")
async def call_status_callback(
    CallSid: str = Form(...),
    CallStatus: str = Form(...),
    campaign_call_id: str = Form(default=""),
):
    """
    Twilio calls this when a call ends or changes status.
    Maps Twilio status strings to our outcome codes.
    """
    log.info("call_status", sid=CallSid, status=CallStatus)

    if not campaign_call_id:
        return {"ok": True}

    outcome_map = {
        "completed": "completed",
        "no-answer": "no_answer",
        "busy": "no_answer",
        "failed": "no_answer",
        "canceled": "no_answer",
    }
    outcome = outcome_map.get(CallStatus, "no_answer")

    async with SessionLocal() as db:
        try:
            record = await db.get(CampaignCall, UUID(campaign_call_id))
            if record and record.status == "calling":
                record.status = outcome
                record.outcome_at = datetime.utcnow()
                await db.commit()
        except Exception as e:
            log.warning("status_update_failed", error=str(e))

    return {"ok": True}


@router.post("/amd_status")
async def amd_status_callback(
    CallSid: str = Form(...),
    AnsweredBy: str = Form(...),
    campaign_call_id: str = Form(default=""),
):
    """
    Answering machine detection result.
    If voicemail detected, mark the call accordingly and hang up.
    Twilio handles the actual hangup via the call flow TwiML.
    """
    log.info("amd_result", sid=CallSid, answered_by=AnsweredBy)

    if AnsweredBy in ("machine_start", "fax"):
        async with SessionLocal() as db:
            try:
                if campaign_call_id:
                    record = await db.get(CampaignCall, UUID(campaign_call_id))
                    if record:
                        record.status = "voicemail"
                        record.outcome_at = datetime.utcnow()
                        await db.commit()
            except Exception as e:
                log.warning("amd_update_failed", error=str(e))

    return {"ok": True}
