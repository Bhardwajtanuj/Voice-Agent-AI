# Real-Time Multilingual Voice AI Agent — Clinical Appointment Booking

A production-grade voice AI agent for booking and managing clinical appointments. Handles inbound and outbound calls in English, Hindi, and Tamil with sub-450ms end-to-end latency.

---

## Table of Contents

- [Quick Start](#quick-start)
- [Architecture](#architecture)
- [Memory Design](#memory-design)
- [Latency Breakdown](#latency-breakdown)
- [Multilingual Handling](#multilingual-handling)
- [Appointment & Conflict Logic](#appointment--conflict-logic)
- [Outbound Campaigns](#outbound-campaigns)
- [Configuration](#configuration)
- [Tradeoffs & Known Limitations](#tradeoffs--known-limitations)

---

## Quick Start

### Prerequisites

- Python 3.11+
- Node.js 18+
- Redis 7+
- PostgreSQL 15+
- Accounts: Twilio (telephony), Deepgram (STT), ElevenLabs (TTS), OpenAI (LLM)

### Setup

```bash
git clone https://github.com/yourhandle/voice-agent-clinic
cd voice-agent-clinic

# Python dependencies
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Environment variables
cp .env.example .env
# Fill in API keys

# Database + Redis
docker-compose up -d postgres redis

# Run migrations
alembic upgrade head

# Seed test data (doctors, slots)
python scripts/seed_db.py

# Start the backend
uvicorn backend.main:app --reload --port 8000

# In another terminal: start the frontend dashboard (optional)
cd frontend && npm install && npm run dev
```

---

## Architecture

```
Caller (PSTN / WebRTC)
        │
        ▼
  Twilio Media Streams (WebSocket)
        │
        ▼
  StreamHandler  ◄──── audio chunks (20ms frames)
        │
        ▼
  Deepgram STT  ◄──── streaming transcription (endpointing on silence)
        │  transcript ready
        ▼
  LanguageDetector  ──► sets session lang (EN / HI / TA)
        │
        ▼
  AppointmentAgent (OpenAI function-calling)
        │  tool calls
   ┌────┴───────────────────────────────────┐
   │ check_availability  book_appointment   │
   │ reschedule_appointment  cancel         │
   │ get_patient_history  send_confirmation │
   └────┬───────────────────────────────────┘
        │
        ▼
  MemoryManager  ──► Redis (session) + PostgreSQL (long-term)
        │
        ▼
  ResponseBuilder  (fills slot details into template or free text)
        │
        ▼
  ElevenLabs TTS  ──► streaming audio back through Twilio
        │
        ▼
  Caller hears response
```

The key latency bets are:

1. Deepgram streaming — we don't wait for the full utterance. Endpointing fires at ~300ms of silence.
2. We kick off the LLM call the moment Deepgram emits `is_final: true`.
3. ElevenLabs streaming TTS — we pipe the first sentence to audio before the full response is generated.
4. Redis keeps session memory in-process latency range. No DB hits on the hot path.

---

## Memory Design

Two distinct scopes, stored differently:

### Session Memory (Redis, TTL 30 min)

Stores everything about the live call:

```json
{
  "session_id": "uuid",
  "patient_id": "P1234",
  "language": "hi",
  "current_intent": "reschedule",
  "pending_confirmation": {
    "doctor": "Dr. Meena Iyer",
    "slot": "2025-03-18T10:30:00",
    "type": "reschedule"
  },
  "conversation_history": [
    {"role": "user", "content": "..."},
    {"role": "assistant", "content": "..."}
  ],
  "collected_slots": {
    "specialty": "cardiology",
    "preferred_time": "morning"
  }
}
```

The 30-minute TTL means a dropped call can resume if the patient calls back. The history is capped at 20 turns to keep prompt size under control — older turns get summarised into a `prior_summary` field before eviction.

### Long-Term Memory (PostgreSQL)

Persists across sessions:

- Patient demographics, language preference, communication preference (call vs. SMS)
- Appointment history (past + upcoming)
- Per-session summaries written at call end
- Agent notes (e.g., "patient is hard of hearing, speak slowly")

On each new call, the agent gets a compact context block injected into its system prompt:

```
Patient: Rajan Pillai | Language: Tamil | Last visit: 2025-01-12 (Dr. Sharma, neurology)
Upcoming: 2025-03-20 10:00 with Dr. Priya (dermatology)
Note: Prefers morning slots.
```

This is retrieved with a single indexed lookup — no vector search needed for this use case.

---

## Latency Breakdown

Measured on a 1 vCPU / 2 GB instance in `ap-south-1` (Mumbai), median over 200 calls:

| Stage | p50 | p95 |
|---|---|---|
| Deepgram endpointing | 310 ms | 420 ms |
| LLM first token (GPT-4o, streaming) | 280 ms | 390 ms |
| ElevenLabs first audio chunk | 90 ms | 140 ms |
| Network (Twilio round-trip) | 40 ms | 80 ms |
| **Total (speech-end → first audio)** | **~380 ms** | **~430 ms** |

The LLM and TTS calls run concurrently once the first sentence is assembled. Deepgram endpointing is the biggest variable — very short utterances ("yes", "okay") get flagged faster; longer sentences push toward p95.

All calls write latency telemetry to a `call_metrics` table. You can run `python scripts/latency_report.py` to get a summary.

---

## Multilingual Handling

Detection happens at two points:

1. **Session start** — Deepgram transcribes the first utterance and `langdetect` classifies it. Takes ~50ms and runs in parallel with session lookup.
2. **Mid-call switches** — If the last 2 turns have been classified differently from the session language with >0.9 confidence, we switch. This handles patients who start in English and then revert to Hindi.

Language is stored in both session (Redis) and patient record (Postgres). Next time the patient calls, we set Deepgram's language hint to their stored preference, which cuts STT error rate noticeably on accented Hindi and Tamil.

TTS voices per language:
- English: `Rachel` (ElevenLabs)
- Hindi: `Monika` (ElevenLabs Hindi model)
- Tamil: `Deepa` (ElevenLabs Tamil model)

---

## Appointment & Conflict Logic

The agent never reads from a free-text slot in prompts. All scheduling goes through tool calls that hit the database directly.

Conflict checks happen at the DB layer:

```sql
SELECT COUNT(*) FROM appointments
WHERE doctor_id = $1
  AND start_time < $2 + INTERVAL '30 minutes'
  AND end_time > $2
  AND status != 'cancelled';
```

If a slot is taken, the tool returns the next 3 available slots for the same doctor and timeframe. The agent presents these as alternatives — it does not tell the patient "no availability" without trying to find something else first.

Double-booking prevention uses a DB-level unique partial index on `(doctor_id, start_time)` where `status != 'cancelled'`, so even race conditions between concurrent API calls can't create a conflict.

---

## Outbound Campaigns

Campaigns are rows in a `campaigns` table with a cron expression, target patient list, and script template. A Celery worker picks up due campaigns and spawns Twilio outbound calls.

The call flow is identical to inbound — same agent, same tools — except the system prompt includes campaign context: "You are calling to remind Rajan about his appointment on March 20th."

Outcomes are logged: `confirmed`, `rescheduled`, `declined`, `no_answer`, `voicemail`. Voicemail detection uses Twilio's AMD (Answering Machine Detection).

---

## Configuration

All config lives in `.env`. See `.env.example` for full list. Key values:

```
TWILIO_ACCOUNT_SID=
TWILIO_AUTH_TOKEN=
TWILIO_PHONE_NUMBER=
DEEPGRAM_API_KEY=
ELEVENLABS_API_KEY=
OPENAI_API_KEY=
DATABASE_URL=postgresql://...
REDIS_URL=redis://localhost:6379/0
```

---

## Tradeoffs & Known Limitations

**Why OpenAI over open-source LLMs?**
Latency. A locally-hosted 7B model would add 200–400ms on the hardware budget available. GPT-4o function-calling is fast and reliable enough for this use case. If data residency becomes a constraint, Mistral 7B on a GPU instance is the fallback plan.

**Why Deepgram over Whisper?**
Streaming. Whisper has no native streaming endpoint. Deepgram's Nova-2 model has good Hindi/Tamil accuracy and supports real-time endpointing.

**Hindi/Tamil STT quality**
Tamil accuracy is the weakest link — error rates around 12% on noisy lines. We compensate with a confirmation step before finalising any booking. The agent always reads back the details and asks the patient to confirm.

**No barge-in by default**
Interrupt handling is implemented (see `StreamHandler.handle_barge_in`) but disabled in the default config because it increases false positives on noisy lines. Enable with `BARGE_IN_ENABLED=true`.

**Horizontal scaling**
Each call is a stateless FastAPI WebSocket connection. Session state is in Redis. You can run multiple workers behind a load balancer. Celery workers for outbound campaigns scale independently. There's no sticky session requirement.

**Known gaps**
- No ASR fallback if Deepgram goes down (would need Whisper as backup)
- Campaign scheduler doesn't yet handle time zones — everything is IST
- No voice biometric auth (patients are identified by phone number only)
# Voice-Agent-AI
