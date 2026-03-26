"""
backend/scheduler/campaign_worker.py

Celery tasks for outbound call campaigns.
Workers pick up pending campaigns and initiate Twilio calls per patient.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Optional
from uuid import UUID

import structlog
from celery import Celery
from twilio.rest import Client as TwilioClient

from backend.config import settings

log = structlog.get_logger()

celery_app = Celery("voice_agent", broker=settings.redis_url)
celery_app.conf.update(
    task_serializer="json",
    result_backend=settings.redis_url,
    worker_concurrency=settings.campaign_worker_concurrency,
    task_acks_late=True,
)

twilio_client = TwilioClient(settings.twilio_account_sid, settings.twilio_auth_token)


@celery_app.task(bind=True, max_retries=2, default_retry_delay=60)
def initiate_campaign_call(self, campaign_call_id: str, patient_phone: str, campaign_id: str):
    """
    Initiates an outbound call for a campaign.
    Twilio calls /twilio/voice when the patient picks up, with campaign params.
    """
    try:
        # Use asyncio.run to call async DB code from sync Celery task
        asyncio.run(_do_initiate(campaign_call_id, patient_phone, campaign_id))
    except Exception as exc:
        log.exception("campaign_call_error", campaign_call_id=campaign_call_id, error=str(exc))
        raise self.retry(exc=exc)


async def _do_initiate(campaign_call_id: str, patient_phone: str, campaign_id: str):
    from backend.db import SessionLocal, CampaignCall

    async with SessionLocal() as db:
        call_record = await db.get(CampaignCall, UUID(campaign_call_id))
        if not call_record:
            return

        # Twilio outbound call; status_callback updates our record
        app_url = f"https://{_get_app_host()}"
        call = twilio_client.calls.create(
            to=patient_phone,
            from_=settings.twilio_phone_number,
            url=f"{app_url}/twilio/voice?campaign_id={campaign_id}&campaign_call_id={campaign_call_id}",
            status_callback=f"{app_url}/twilio/call_status",
            status_callback_method="POST",
            machine_detection="AsyncAMD",
            async_amd_status_callback=f"{app_url}/twilio/amd_status",
        )

        call_record.call_sid = call.sid
        call_record.status = "calling"
        call_record.attempted_at = datetime.utcnow()
        await db.commit()
        log.info("outbound_call_initiated", sid=call.sid, patient=patient_phone)


def _get_app_host() -> str:
    # In production this would come from env/config
    return "your-app-domain.com"


@celery_app.task
def run_due_campaigns():
    """
    Beat task: runs every minute to find campaigns due now and enqueue calls.
    Register in celery beat schedule.
    """
    asyncio.run(_find_and_enqueue_campaigns())


async def _find_and_enqueue_campaigns():
    from backend.db import SessionLocal, Campaign, CampaignCall, Patient

    async with SessionLocal() as db:
        from sqlalchemy import select, and_

        now = datetime.utcnow()
        q = select(Campaign).where(
            and_(
                Campaign.status == "pending",
                Campaign.scheduled_at <= now,
            )
        )
        campaigns = (await db.execute(q)).scalars().all()

        for campaign in campaigns:
            campaign.status = "running"
            # Get pending calls for this campaign
            calls_q = (
                select(CampaignCall, Patient)
                .join(Patient, CampaignCall.patient_id == Patient.id)
                .where(
                    CampaignCall.campaign_id == campaign.id,
                    CampaignCall.status == "pending",
                )
            )
            rows = (await db.execute(calls_q)).all()
            for call_record, patient in rows:
                initiate_campaign_call.delay(
                    str(call_record.id),
                    patient.phone,
                    str(campaign.id),
                )

        await db.commit()
        log.info("campaigns_enqueued", count=len(campaigns))


# Celery beat schedule
celery_app.conf.beat_schedule = {
    "run-due-campaigns": {
        "task": "backend.scheduler.campaign_worker.run_due_campaigns",
        "schedule": 60.0,  # every minute
    },
}
