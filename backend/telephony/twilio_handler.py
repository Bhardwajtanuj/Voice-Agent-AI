"""
backend/telephony/twilio_handler.py

Twilio Media Streams handler.
Each inbound call gets a WebSocket connection here.
This is where the real-time pipeline runs:
  audio in → STT → agent → TTS → audio out

Also supports a text simulation mode (no Twilio needed):
  text_input event → agent → agent_text event back to terminal simulator
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Optional
from uuid import UUID

import structlog
from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import PlainTextResponse
from twilio.twiml.voice_response import Connect, VoiceResponse

from backend.agents.appointment_agent import run_agent
from backend.agents.language_detector import SessionLanguageTracker
from backend.cache import get_patient_language, set_patient_language
from backend.config import settings
from backend.db import SessionLocal
from backend.memory.patient_memory import (
    get_patient_context_block,
    lookup_patient_by_phone,
    save_session_summary,
    update_language_preference,
)
from backend.memory.session_memory import SessionMemory
from backend.telephony.stt import DeepgramSTT
from backend.telephony.tts import encode_audio_for_twilio, synthesise_streaming
from backend.metrics import record_latency

log = structlog.get_logger()
router = APIRouter()
session_memory = SessionMemory()


@router.post("/voice")
async def handle_incoming_call(request: Request) -> PlainTextResponse:
    """
    Twilio hits this when a call comes in.
    Returns TwiML that opens a Media Stream back to our WebSocket.
    """
    form = await request.form()
    call_sid = form.get("CallSid", "unknown")
    log.info("inbound_call", call_sid=call_sid)

    host = request.headers.get("host", "localhost")
    ws_url = f"wss://{host}/twilio/stream"

    vr = VoiceResponse()
    connect = Connect()
    connect.stream(url=ws_url, name="voice_stream")
    vr.append(connect)
    return PlainTextResponse(str(vr), media_type="text/xml")


@router.websocket("/stream")
async def media_stream(websocket: WebSocket) -> None:
    await websocket.accept()
    call_sid: Optional[str] = None
    session = None
    stt: Optional[DeepgramSTT] = None
    lang_tracker: Optional[SessionLanguageTracker] = None
    patient_context_block = ""
    sim_mode = False   # True when using terminal simulator (text_input events)

    speech_end_time: Optional[float] = None
    processing = False

    async def on_transcript(text: str, is_final: bool) -> None:
        nonlocal speech_end_time, processing, session
        if not is_final or not text.strip():
            return
        if processing:
            return
        processing = True
        speech_end_time = time.perf_counter()
        log.info("transcript_final", text=text[:100])

        if lang_tracker and session:
            new_lang = lang_tracker.update(text)
            if new_lang != session.language:
                session.language = new_lang

        try:
            await process_turn(text)
        finally:
            processing = False

    async def process_turn(user_text: str) -> None:
        nonlocal session

        t_speech_end = speech_end_time or time.perf_counter()

        response_text, llm_first_token_ms = await run_agent(
            session=session,
            user_message=user_text,
            patient_context_block=patient_context_block,
        )

        t_after_llm = time.perf_counter()

        if not response_text:
            return

        session.add_turn("user", user_text)
        session.add_turn("assistant", response_text)
        await session_memory.save(session)

        if sim_mode:
            # Text simulator — send response as JSON text event
            await websocket.send_json({
                "event": "agent_text",
                "text": response_text,
            })
            log.info("sim_response", text=response_text[:120])
            return

        # Real call — stream TTS audio back
        first_audio_chunk = True
        t_first_audio = None
        total_latency_ms = None

        async for audio_chunk in synthesise_streaming(response_text, session.language):
            if first_audio_chunk:
                t_first_audio = time.perf_counter()
                total_latency_ms = int((t_first_audio - t_speech_end) * 1000)
                first_audio_chunk = False
                log.info("latency", total_ms=total_latency_ms, llm_ms=llm_first_token_ms)

            encoded = encode_audio_for_twilio(audio_chunk)
            await websocket.send_json({
                "event": "media",
                "streamSid": call_sid,
                "media": {"payload": encoded},
            })

        if total_latency_ms is not None and call_sid:
            await record_latency(
                call_sid=call_sid,
                session_id=session.session_id,
                llm_first_token_ms=llm_first_token_ms,
                tts_first_chunk_ms=int((t_first_audio - t_after_llm) * 1000) if t_first_audio else 0,
                total_latency_ms=total_latency_ms,
                language=session.language,
            )

    async def init_session(call_sid_val: str, caller_phone: str, language: str) -> None:
        nonlocal session, lang_tracker, patient_context_block, stt

        session = await session_memory.create(call_sid=call_sid_val)

        async with SessionLocal() as db:
            patient = None
            if caller_phone:
                patient = await lookup_patient_by_phone(caller_phone, db)

            if patient:
                session.patient_id = str(patient.id)
                session.patient_name = patient.name
                cached_lang = await get_patient_language(str(patient.id))
                session.language = cached_lang or patient.language or language
                patient_context_block = await get_patient_context_block(patient.id, db)
            else:
                session.language = language

        lang_tracker = SessionLanguageTracker(initial_language=session.language)
        await session_memory.save(session)

        if not sim_mode:
            stt = DeepgramSTT(language=session.language)
            await stt.connect(on_transcript)

    try:
        async for raw in websocket.iter_text():
            data = json.loads(raw)
            event = data.get("event")

            if event == "start":
                meta = data.get("start", {})
                call_sid = meta.get("callSid") or meta.get("streamSid")
                caller_phone = meta.get("customParameters", {}).get("caller", "")
                language = meta.get("customParameters", {}).get("language", "en")

                log.info("stream_start", call_sid=call_sid, caller=caller_phone)
                await init_session(call_sid or "unknown", caller_phone, language)

                # Greet
                greeting = _greeting(session.language, session.patient_name)
                session.add_turn("assistant", greeting)
                await session_memory.save(session)

                if sim_mode:
                    await websocket.send_json({"event": "agent_text", "text": greeting})
                else:
                    async for audio_chunk in synthesise_streaming(greeting, session.language):
                        encoded = encode_audio_for_twilio(audio_chunk)
                        await websocket.send_json({
                            "event": "media",
                            "streamSid": call_sid,
                            "media": {"payload": encoded},
                        })

            elif event == "text_input":
                # Terminal simulator sends this instead of audio
                nonlocal sim_mode
                sim_mode = True
                text = data.get("text", "").strip()
                lang_hint = data.get("language", "en")

                if session is None:
                    call_sid = f"SIM-{int(time.time())}"
                    await init_session(call_sid, "", lang_hint)
                    greeting = _greeting(session.language, session.patient_name)
                    session.add_turn("assistant", greeting)
                    await session_memory.save(session)
                    await websocket.send_json({"event": "agent_text", "text": greeting})

                if text:
                    speech_end_time = time.perf_counter()
                    if lang_tracker:
                        session.language = lang_tracker.update(text)
                    processing = True
                    try:
                        await process_turn(text)
                    finally:
                        processing = False

            elif event == "media":
                if stt and not sim_mode:
                    audio_b64 = data.get("media", {}).get("payload", "")
                    if audio_b64:
                        import base64
                        audio_bytes = base64.b64decode(audio_b64)
                        await stt.send_audio(audio_bytes)

            elif event == "stop":
                log.info("stream_stop", call_sid=call_sid)
                break

    except WebSocketDisconnect:
        log.info("websocket_disconnect", call_sid=call_sid)
    except Exception as exc:
        log.exception("stream_error", error=str(exc), call_sid=call_sid)
    finally:
        if stt:
            await stt.disconnect()

        if session:
            if session.patient_id:
                await set_patient_language(session.patient_id, session.language)
                async with SessionLocal() as db:
                    await update_language_preference(UUID(session.patient_id), session.language, db)
                    if session.conversation_history:
                        last_assistant = [
                            t["content"] for t in session.conversation_history
                            if t["role"] == "assistant"
                        ]
                        outcome = "no_action"
                        if last_assistant:
                            c = last_assistant[-1].lower()
                            if "reschedul" in c:
                                outcome = "rescheduled"
                            elif "cancel" in c:
                                outcome = "cancelled"
                            elif "book" in c or "confirm" in c:
                                outcome = "booked"

                        await save_session_summary(
                            patient_id=UUID(session.patient_id),
                            session_id=session.session_id,
                            summary=f"Call ended. Turns: {len(session.conversation_history)}",
                            language=session.language,
                            outcome=outcome,
                            db=db,
                        )

            await session_memory.delete(session.session_id)


def _greeting(language: str, patient_name: Optional[str]) -> str:
    name_part = f", {patient_name}" if patient_name else ""
    return {
        "en": f"Hello{name_part}, this is the clinic appointment assistant. How can I help you today?",
        "hi": f"नमस्ते{name_part}, मैं क्लिनिक अपॉइंटमेंट असिस्टेंट हूँ। आज मैं आपकी कैसे मदद कर सकता हूँ?",
        "ta": f"வணக்கம்{name_part}, நான் கிளினிக் அப்பாயின்ட்மென்ட் உதவியாளர். இன்று நான் உங்களுக்கு எப்படி உதவலாம்?",
    }.get(language, f"Hello{name_part}, this is the clinic appointment assistant. How can I help you today?")
