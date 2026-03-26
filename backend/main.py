"""
backend/main.py

Entry point. Registers routes, initialises DB pool and Redis on startup.
"""

import asyncio
import structlog
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.config import settings
from backend.db import init_db, close_db
from backend.cache import init_redis, close_redis
from backend.telephony.twilio_handler import router as twilio_router
from backend.scheduler.campaign_router import router as campaign_router
from backend.metrics import metrics_router

log = structlog.get_logger()


@asynccontextmanager
async def lifespan(app: FastAPI):
    log.info("starting up")
    await init_db()
    await init_redis()
    yield
    await close_db()
    await close_redis()
    log.info("shut down cleanly")


app = FastAPI(title="Clinical Voice Agent", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(twilio_router, prefix="/twilio")
app.include_router(campaign_router, prefix="/campaigns")
app.include_router(metrics_router, prefix="/metrics")


@app.get("/health")
async def health():
    return {"status": "ok"}
