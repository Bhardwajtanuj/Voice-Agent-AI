"""
backend/metrics.py

Latency telemetry. record_latency() is called after each agent turn.
The /metrics/latency endpoint returns p50/p95 stats for the dashboard.
"""

from __future__ import annotations

from fastapi import APIRouter
from sqlalchemy import select, func, text

from backend.db import SessionLocal, CallMetric

metrics_router = APIRouter()


async def record_latency(
    call_sid: str,
    session_id: str,
    llm_first_token_ms: int,
    tts_first_chunk_ms: int,
    total_latency_ms: int,
    language: str,
) -> None:
    async with SessionLocal() as db:
        db.add(
            CallMetric(
                call_sid=call_sid,
                session_id=session_id,
                llm_first_token_ms=llm_first_token_ms,
                tts_first_chunk_ms=tts_first_chunk_ms,
                total_latency_ms=total_latency_ms,
                language=language,
            )
        )
        await db.commit()


@metrics_router.get("/latency")
async def get_latency_summary():
    """
    Returns p50 and p95 total latency, plus per-language breakdown.
    Uses PostgreSQL percentile_cont — not portable to SQLite.
    """
    async with SessionLocal() as db:
        result = await db.execute(
            text(
                """
                SELECT
                    COUNT(*)                                                        AS total_calls,
                    PERCENTILE_CONT(0.50) WITHIN GROUP (ORDER BY total_latency_ms) AS p50_ms,
                    PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY total_latency_ms) AS p95_ms,
                    PERCENTILE_CONT(0.50) WITHIN GROUP (ORDER BY llm_first_token_ms) AS llm_p50_ms,
                    PERCENTILE_CONT(0.50) WITHIN GROUP (ORDER BY tts_first_chunk_ms) AS tts_p50_ms
                FROM call_metrics
                """
            )
        )
        row = result.fetchone()
        if not row or row.total_calls == 0:
            return {"message": "No data yet"}

        lang_result = await db.execute(
            text(
                """
                SELECT
                    language,
                    COUNT(*) AS calls,
                    PERCENTILE_CONT(0.50) WITHIN GROUP (ORDER BY total_latency_ms) AS p50_ms
                FROM call_metrics
                GROUP BY language
                """
            )
        )
        by_lang = [
            {"language": r.language, "calls": r.calls, "p50_ms": round(r.p50_ms)}
            for r in lang_result.fetchall()
        ]

        return {
            "total_calls": row.total_calls,
            "total_latency_p50_ms": round(row.p50_ms),
            "total_latency_p95_ms": round(row.p95_ms),
            "llm_first_token_p50_ms": round(row.llm_p50_ms),
            "tts_first_chunk_p50_ms": round(row.tts_p50_ms),
            "by_language": by_lang,
        }
