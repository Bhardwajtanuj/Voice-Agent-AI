"""
backend/agents/appointment_agent.py

The main reasoning agent. Takes conversation history + context,
calls Ollama (local LLM, no API key) with function definitions,
and returns the final response text.

Ollama exposes an OpenAI-compatible /v1 endpoint so the openai SDK
works unchanged — just point base_url at localhost:11434.

Setup:
  1. Install Ollama from https://ollama.com
  2. ollama pull llama3.1        (4.7GB, good function-calling)
  3. ollama serve                (runs on localhost:11434)
"""

from __future__ import annotations

import json
import time
from typing import Optional

import structlog
from openai import AsyncOpenAI

from backend.config import settings
from backend.memory.session_memory import SessionState
from backend.tools.appointment_tools import TOOL_DEFINITIONS, dispatch_tool

log = structlog.get_logger()

# Ollama runs locally — no API key needed
# If OLLAMA_BASE_URL is not set in .env, defaults to localhost
client = AsyncOpenAI(
    base_url=getattr(settings, "ollama_base_url", "http://localhost:11434/v1"),
    api_key="ollama",   # required by the SDK but ignored by Ollama
)

SYSTEM_PROMPT_TEMPLATE = """You are a clinical appointment booking assistant for a digital healthcare platform.
You handle appointment bookings, rescheduling, and cancellations.
Current conversation language: {language}. Respond ONLY in this language.

{patient_context}

Guidelines:
- Always use the available tools to check slots and confirm bookings. Never invent availability.
- Before completing any booking, reschedule, or cancellation, read back the details and ask the patient to confirm.
- If a requested slot is not available, immediately offer alternatives from check_availability results.
- For rescheduling, get the patient's current appointment ID from get_patient_appointments first.
- If the patient is unclear, ask one clarifying question at a time.
- Keep responses concise — this is a phone call. No long paragraphs.
- If patient switches language mid-call, seamlessly continue in the new language.
- For outbound calls: {outbound_context}
"""

OUTBOUND_CONTEXT_DEFAULT = "this is an inbound patient call."
OUTBOUND_CONTEXT_CAMPAIGN = (
    "you initiated this call for a campaign. Your opening should briefly introduce yourself "
    "and the purpose of the call, then proceed naturally."
)


async def run_agent(
    session: SessionState,
    user_message: str,
    patient_context_block: str = "",
) -> tuple[str, int]:
    """
    Runs one turn of the agent loop.
    Returns (response_text, llm_first_token_ms).
    """
    outbound_ctx = (
        OUTBOUND_CONTEXT_CAMPAIGN if session.is_outbound
        else OUTBOUND_CONTEXT_DEFAULT
    )

    system_prompt = SYSTEM_PROMPT_TEMPLATE.format(
        language=_lang_label(session.language),
        patient_context=patient_context_block or session.build_prompt_context(),
        outbound_context=outbound_ctx,
    )

    messages = [{"role": "system", "content": system_prompt}]
    messages += session.conversation_history
    messages.append({"role": "user", "content": user_message})

    model = getattr(settings, "ollama_model", "llama3.1")

    t0 = time.perf_counter()
    first_token_ms = 0
    response_text = ""

    # Allow up to 3 tool-call iterations
    for iteration in range(3):
        response = await client.chat.completions.create(
            model=model,
            messages=messages,
            tools=TOOL_DEFINITIONS,
            tool_choice="auto",
            stream=False,
            temperature=0.2,
        )

        if first_token_ms == 0:
            first_token_ms = int((time.perf_counter() - t0) * 1000)

        choice = response.choices[0]
        msg = choice.message

        if msg.tool_calls:
            messages.append(msg)

            for tool_call in msg.tool_calls:
                tool_name = tool_call.function.name
                tool_args = tool_call.function.arguments
                log.info("tool_call", name=tool_name, args=tool_args[:200])

                result = await dispatch_tool(tool_name, tool_args)
                log.info("tool_result", name=tool_name, result=result[:300])

                messages.append({
                    "role": "tool",
                    "tool_call_id": tool_call.id,
                    "content": result,
                })
            continue

        response_text = msg.content or ""
        break

    return response_text, first_token_ms


def _lang_label(code: str) -> str:
    return {"en": "English", "hi": "Hindi", "ta": "Tamil"}.get(code, "English")
