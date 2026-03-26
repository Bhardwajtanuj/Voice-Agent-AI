"""
scripts/simulate_call.py

Simulates a voice call entirely from the terminal — no Twilio account needed.
Talks to the FastAPI WebSocket directly using typed text input.
The full pipeline runs: text → agent (Ollama) → tools → DB → response text printed.

Usage:
    # Terminal 1 — start the server
    uvicorn backend.main:app --reload --port 8000

    # Terminal 2 — run a simulated call
    python scripts/simulate_call.py

    # Simulate as a specific patient (must exist in DB after seed)
    python scripts/simulate_call.py --phone +919876543210

    # Simulate in Hindi
    python scripts/simulate_call.py --lang hi

Options:
    --phone   Caller phone number (looked up in DB for patient context)
    --lang    Starting language: en | hi | ta  (default: en)
    --url     WebSocket URL (default: ws://localhost:8000/twilio/stream)
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import uuid

import websockets


BANNER = """
╔══════════════════════════════════════════════════╗
║   Clinical Voice Agent — Terminal Simulator      ║
║   Type your message and press Enter.             ║
║   Type 'quit' or Ctrl+C to end the call.        ║
╚══════════════════════════════════════════════════╝
"""


async def run_simulation(
    ws_url: str,
    phone: str,
    lang: str,
) -> None:
    print(BANNER)
    print(f"Connecting to {ws_url} ...")

    async with websockets.connect(ws_url) as ws:
        call_sid = f"SIM-{uuid.uuid4().hex[:8].upper()}"

        # Send Twilio-style start event
        await ws.send(json.dumps({
            "event": "start",
            "start": {
                "callSid": call_sid,
                "streamSid": call_sid,
                "customParameters": {
                    "caller": phone,
                    "language": lang,
                },
            },
        }))

        print(f"Call started  (SID: {call_sid}  phone: {phone}  lang: {lang})\n")

        # Receiver task — prints agent responses
        async def receive_loop():
            try:
                async for raw in ws:
                    data = json.loads(raw)
                    if data.get("event") == "agent_text":
                        # Custom event we inject below for text mode
                        print(f"\nAgent: {data['text']}\n")
            except websockets.ConnectionClosed:
                pass

        receiver = asyncio.create_task(receive_loop())

        # Input loop — send typed messages as transcript events
        loop = asyncio.get_event_loop()
        try:
            while True:
                try:
                    text = await loop.run_in_executor(
                        None, lambda: input("You: ").strip()
                    )
                except EOFError:
                    break

                if not text:
                    continue
                if text.lower() in ("quit", "exit", "bye"):
                    break

                # Send as a pre-transcribed text event
                # twilio_handler checks for this event type in text-sim mode
                await ws.send(json.dumps({
                    "event": "text_input",
                    "text": text,
                    "language": lang,
                }))

        except (KeyboardInterrupt, asyncio.CancelledError):
            pass
        finally:
            await ws.send(json.dumps({"event": "stop"}))
            receiver.cancel()
            print("\nCall ended.")


def main():
    parser = argparse.ArgumentParser(description="Simulate a voice agent call from terminal")
    parser.add_argument("--phone", default="+919876543210", help="Caller phone number")
    parser.add_argument("--lang", default="en", choices=["en", "hi", "ta"])
    parser.add_argument("--url", default="ws://localhost:8000/twilio/stream")
    args = parser.parse_args()

    asyncio.run(run_simulation(args.url, args.phone, args.lang))


if __name__ == "__main__":
    main()
