"""
backend/cache.py

Redis session store. All session reads/writes go through here.
Session keys: session:{session_id}
Patient language cache: patient_lang:{patient_id}
"""

import json
from typing import Any, Optional

import redis.asyncio as aioredis
import structlog

from backend.config import settings

log = structlog.get_logger()

_redis: Optional[aioredis.Redis] = None


async def init_redis():
    global _redis
    _redis = aioredis.from_url(settings.redis_url, decode_responses=True)
    await _redis.ping()
    log.info("redis connected")


async def close_redis():
    if _redis:
        await _redis.aclose()


def _client() -> aioredis.Redis:
    if _redis is None:
        raise RuntimeError("Redis not initialised")
    return _redis


# ── Session ────────────────────────────────────────────────────────────────

async def get_session(session_id: str) -> Optional[dict]:
    raw = await _client().get(f"session:{session_id}")
    return json.loads(raw) if raw else None


async def set_session(session_id: str, data: dict, ttl: int = None) -> None:
    ttl = ttl or settings.session_ttl_seconds
    await _client().setex(f"session:{session_id}", ttl, json.dumps(data))


async def delete_session(session_id: str) -> None:
    await _client().delete(f"session:{session_id}")


async def refresh_session_ttl(session_id: str, ttl: int = None) -> None:
    ttl = ttl or settings.session_ttl_seconds
    await _client().expire(f"session:{session_id}", ttl)


# ── Patient language preference (short-lived cache) ────────────────────────

async def get_patient_language(patient_id: str) -> Optional[str]:
    return await _client().get(f"patient_lang:{patient_id}")


async def set_patient_language(patient_id: str, lang: str) -> None:
    # 7-day cache
    await _client().setex(f"patient_lang:{patient_id}", 604800, lang)


# ── Distributed lock (prevent race on appointment booking) ─────────────────

async def acquire_slot_lock(doctor_id: str, start_time: str, ttl_ms: int = 5000) -> bool:
    key = f"slot_lock:{doctor_id}:{start_time}"
    result = await _client().set(key, "1", px=ttl_ms, nx=True)
    return result is not None


async def release_slot_lock(doctor_id: str, start_time: str) -> None:
    key = f"slot_lock:{doctor_id}:{start_time}"
    await _client().delete(key)
