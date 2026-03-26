"""
backend/scheduler/campaign_router.py

REST API for creating and inspecting outbound campaigns.
"""

from __future__ import annotations

from datetime import datetime
from typing import List, Optional
from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy import select

from backend.db import Campaign, CampaignCall, Patient, SessionLocal

router = APIRouter()


class CampaignCreate(BaseModel):
    name: str
    campaign_type: str  # reminder | follow_up | general
    script_template: str
    scheduled_at: datetime
    patient_ids: List[str]


class CampaignResponse(BaseModel):
    id: str
    name: str
    status: str
    scheduled_at: datetime
    call_count: int


@router.post("/", response_model=CampaignResponse)
async def create_campaign(body: CampaignCreate):
    async with SessionLocal() as db:
        campaign = Campaign(
            name=body.name,
            campaign_type=body.campaign_type,
            script_template=body.script_template,
            scheduled_at=body.scheduled_at,
            status="pending",
        )
        db.add(campaign)
        await db.flush()  # get campaign.id before adding calls

        for pid in body.patient_ids:
            db.add(CampaignCall(campaign_id=campaign.id, patient_id=UUID(pid)))

        await db.commit()
        await db.refresh(campaign)

        return CampaignResponse(
            id=str(campaign.id),
            name=campaign.name,
            status=campaign.status,
            scheduled_at=campaign.scheduled_at,
            call_count=len(body.patient_ids),
        )


@router.get("/{campaign_id}")
async def get_campaign(campaign_id: str):
    async with SessionLocal() as db:
        campaign = await db.get(Campaign, UUID(campaign_id))
        if not campaign:
            raise HTTPException(status_code=404, detail="Campaign not found")

        calls_q = select(CampaignCall).where(CampaignCall.campaign_id == campaign.id)
        calls = (await db.execute(calls_q)).scalars().all()

        outcomes = {}
        for c in calls:
            outcomes[c.status] = outcomes.get(c.status, 0) + 1

        return {
            "id": str(campaign.id),
            "name": campaign.name,
            "status": campaign.status,
            "scheduled_at": campaign.scheduled_at,
            "outcomes": outcomes,
            "total_calls": len(calls),
        }


@router.get("/")
async def list_campaigns():
    async with SessionLocal() as db:
        result = await db.execute(
            select(Campaign).order_by(Campaign.scheduled_at.desc()).limit(20)
        )
        campaigns = result.scalars().all()
        return [
            {"id": str(c.id), "name": c.name, "status": c.status, "scheduled_at": c.scheduled_at}
            for c in campaigns
        ]
