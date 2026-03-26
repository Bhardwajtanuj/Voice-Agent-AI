"""
scripts/latency_report.py

Prints a latency summary from call_metrics.
Run after some test calls: python scripts/latency_report.py
"""

import asyncio
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from sqlalchemy import text
from backend.db import engine


async def report():
    async with engine.connect() as conn:
        result = await conn.execute(
            text(
                """
                SELECT
                    COUNT(*) AS calls,
                    ROUND(PERCENTILE_CONT(0.50) WITHIN GROUP (ORDER BY total_latency_ms))  AS total_p50,
                    ROUND(PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY total_latency_ms))  AS total_p95,
                    ROUND(PERCENTILE_CONT(0.50) WITHIN GROUP (ORDER BY llm_first_token_ms)) AS llm_p50,
                    ROUND(PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY llm_first_token_ms)) AS llm_p95,
                    ROUND(PERCENTILE_CONT(0.50) WITHIN GROUP (ORDER BY tts_first_chunk_ms)) AS tts_p50,
                    ROUND(PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY tts_first_chunk_ms)) AS tts_p95
                FROM call_metrics
                """
            )
        )
        row = result.fetchone()

        if not row or row.calls == 0:
            print("No call metrics recorded yet.")
            return

        print("=" * 50)
        print(f"  Total calls measured : {row.calls}")
        print(f"  End-to-end latency   : p50={row.total_p50}ms  p95={row.total_p95}ms")
        print(f"  LLM first token      : p50={row.llm_p50}ms  p95={row.llm_p95}ms")
        print(f"  TTS first chunk      : p50={row.tts_p50}ms  p95={row.tts_p95}ms")
        print("=" * 50)

        # Per-language breakdown
        lang_result = await conn.execute(
            text(
                """
                SELECT
                    language,
                    COUNT(*) AS calls,
                    ROUND(PERCENTILE_CONT(0.50) WITHIN GROUP (ORDER BY total_latency_ms)) AS p50
                FROM call_metrics
                GROUP BY language
                ORDER BY calls DESC
                """
            )
        )
        print("\nBy language:")
        for r in lang_result.fetchall():
            print(f"  {r.language.upper():4s}  calls={r.calls}  p50={r.p50}ms")


if __name__ == "__main__":
    asyncio.run(report())
