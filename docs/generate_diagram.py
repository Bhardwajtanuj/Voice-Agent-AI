"""
Generate architecture diagram as PNG.
"""

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
from matplotlib.patches import FancyBboxPatch, FancyArrowPatch

fig, ax = plt.subplots(figsize=(16, 11))
ax.set_xlim(0, 16)
ax.set_ylim(0, 11)
ax.axis("off")
fig.patch.set_facecolor("#F7F8FA")

# ── colour palette ──────────────────────────────────────────────────────────
C_BLUE   = "#2563EB"   # telephony
C_TEAL   = "#0D9488"   # STT / TTS
C_PURPLE = "#7C3AED"   # LLM / agent
C_GREEN  = "#16A34A"   # tools
C_AMBER  = "#D97706"   # memory
C_SLATE  = "#475569"   # storage
C_WHITE  = "#FFFFFF"
C_BORDER = "#CBD5E1"
C_TEXT   = "#1E293B"
C_GRAY   = "#94A3B8"

def box(ax, x, y, w, h, label, sublabel="", color=C_BLUE, fontsize=10):
    rect = FancyBboxPatch(
        (x, y), w, h,
        boxstyle="round,pad=0.08",
        linewidth=1.5,
        edgecolor=color,
        facecolor=C_WHITE,
    )
    ax.add_patch(rect)
    ty = y + h / 2 + (0.12 if sublabel else 0)
    ax.text(x + w / 2, ty, label, ha="center", va="center",
            fontsize=fontsize, fontweight="bold", color=color)
    if sublabel:
        ax.text(x + w / 2, y + h / 2 - 0.2, sublabel, ha="center", va="center",
                fontsize=7.5, color=C_GRAY)

def arrow(ax, x1, y1, x2, y2, label="", color=C_BORDER):
    ax.annotate(
        "", xy=(x2, y2), xytext=(x1, y1),
        arrowprops=dict(arrowstyle="-|>", color=color, lw=1.4),
    )
    if label:
        mx, my = (x1 + x2) / 2, (y1 + y2) / 2
        ax.text(mx + 0.05, my + 0.1, label, fontsize=7, color=C_GRAY, ha="center")

def section_bg(ax, x, y, w, h, label, color):
    rect = FancyBboxPatch(
        (x, y), w, h,
        boxstyle="round,pad=0.1",
        linewidth=1,
        edgecolor=color,
        facecolor=color + "18",  # 10% alpha
        zorder=0,
    )
    ax.add_patch(rect)
    ax.text(x + 0.15, y + h - 0.22, label, fontsize=7.5,
            color=color, fontweight="bold", va="top")

# ── Title ───────────────────────────────────────────────────────────────────
ax.text(8, 10.6, "Real-Time Multilingual Voice AI Agent — Architecture",
        ha="center", va="center", fontsize=14, fontweight="bold", color=C_TEXT)
ax.text(8, 10.25, "Clinical Appointment Booking  |  Python · FastAPI · OpenAI · Deepgram · ElevenLabs · Twilio",
        ha="center", va="center", fontsize=8.5, color=C_GRAY)

# ── Section backgrounds ─────────────────────────────────────────────────────
section_bg(ax, 0.3, 7.3, 3.2, 2.3, "TELEPHONY", C_BLUE)
section_bg(ax, 0.3, 4.1, 3.2, 2.9, "SPEECH I/O", C_TEAL)
section_bg(ax, 3.9, 4.1, 5.4, 5.5, "AGENT CORE", C_PURPLE)
section_bg(ax, 9.7, 4.1, 6.0, 5.5, "TOOLS & SCHEDULING", C_GREEN)
section_bg(ax, 0.3, 0.4, 15.4, 3.4, "PERSISTENCE", C_SLATE)

# ── Telephony column ────────────────────────────────────────────────────────
box(ax, 0.6, 8.8, 2.6, 0.65, "PSTN / WebRTC Caller", "", C_BLUE, 9)
box(ax, 0.6, 7.55, 2.6, 0.75, "Twilio Media Streams", "WebSocket · mulaw 8kHz", C_BLUE, 9)

arrow(ax, 1.9, 8.8, 1.9, 8.3)
arrow(ax, 1.9, 7.55, 1.9, 7.0)

# ── Speech I/O column ───────────────────────────────────────────────────────
box(ax, 0.6, 5.9, 2.6, 0.85, "Deepgram STT", "Nova-2 · EN/HI/TA · streaming\nendpointing=300ms", C_TEAL, 8.5)
box(ax, 0.6, 4.35, 2.6, 0.85, "ElevenLabs TTS", "eleven_turbo_v2 · streaming\nulaw_8000 output", C_TEAL, 8.5)

arrow(ax, 1.9, 6.9, 1.9, 6.75)   # twilio → STT
arrow(ax, 1.9, 5.9, 1.9, 5.1)    # STT → (goes right to agent)
arrow(ax, 1.9, 5.2, 1.9, 5.2)
# TTS audio back to Twilio
arrow(ax, 1.9, 5.2, 1.9, 4.35, label="audio chunks", color=C_TEAL)
arrow(ax, 1.9, 4.35, 1.9, 7.55, color=C_TEAL)

# ── Agent core ──────────────────────────────────────────────────────────────
box(ax, 4.1, 8.2, 5.0, 0.9,  "StreamHandler", "per-call WebSocket loop · barge-in detection", C_PURPLE, 9)
box(ax, 4.1, 6.8, 5.0, 1.05, "LanguageDetector", "langdetect · session window=2\nEN/HI/TA · mid-call switching", C_PURPLE, 8.5)
box(ax, 4.1, 5.2, 5.0, 1.3,  "AppointmentAgent", "OpenAI GPT-4o · function-calling\ntool loop (max 3 iter) · temp=0.2", C_PURPLE, 9)
box(ax, 4.1, 4.25, 5.0, 0.7, "SessionMemory", "Redis · TTL 30 min · history cap 20", C_AMBER, 8.5)

arrow(ax, 3.1, 6.2, 4.1, 8.2, label="transcript", color=C_PURPLE)   # STT → StreamHandler
arrow(ax, 6.6, 8.2, 6.6, 7.85, color=C_PURPLE)                       # StreamHandler → LangDetect
arrow(ax, 6.6, 6.8, 6.6, 6.5,  color=C_PURPLE)                       # LangDetect → Agent
arrow(ax, 6.6, 5.2, 6.6, 4.95, color=C_AMBER)                        # Agent → Session r/w
arrow(ax, 3.1, 5.6, 4.1, 5.6,  label="response text", color=C_TEAL)  # Agent → TTS

# ── Tools column ────────────────────────────────────────────────────────────
box(ax, 9.9, 8.3, 2.5, 0.72, "check_availability", "queries DoctorSlot + Appointment", C_GREEN, 8)
box(ax, 9.9, 7.35, 2.5, 0.72, "book_appointment",   "Redis slot lock → INSERT",        C_GREEN, 8)
box(ax, 9.9, 6.4,  2.5, 0.72, "reschedule_appointment", "free old slot → lock new",    C_GREEN, 8)
box(ax, 9.9, 5.45, 2.5, 0.72, "cancel_appointment", "marks cancelled, frees slot",      C_GREEN, 8)
box(ax, 9.9, 4.5,  2.5, 0.72, "get_patient_appointments", "upcoming + history lookup",  C_GREEN, 8)

# brace from agent to tools
for ty in [8.65, 7.70, 6.75, 5.80, 4.85]:
    arrow(ax, 9.1, 5.85, 9.9, ty, color=C_GREEN)

# Campaign scheduler
box(ax, 12.7, 6.7, 2.8, 1.1, "Campaign Scheduler", "Celery beat · 1-min poll\nAMD detection · outcome log", C_GREEN, 8.5)
box(ax, 12.7, 5.2, 2.8, 1.1, "Outbound Calls", "Twilio.calls.create()\nAMD + status callbacks", C_BLUE, 8.5)
arrow(ax, 14.1, 6.7, 14.1, 6.3, color=C_GREEN)

# ── Persistence row ─────────────────────────────────────────────────────────
box(ax, 0.6,  0.65, 3.0, 1.05, "Redis",           "Sessions · slot locks\npatient lang cache", C_AMBER, 8.5)
box(ax, 4.1,  0.65, 3.0, 1.05, "PostgreSQL",       "Patients · Doctors · Appointments\nCampaigns · call_metrics", C_SLATE, 8.5)
box(ax, 7.6,  0.65, 3.0, 1.05, "SessionSummary",   "Written at call end\nlanguage + outcome", C_SLATE, 8.5)
box(ax, 11.1, 0.65, 4.4, 1.05, "Latency Telemetry", "call_metrics table\np50/p95 via /metrics/latency", C_SLATE, 8.5)

# connections down to persistence
arrow(ax, 2.1,  4.25, 2.1,  1.7,  color=C_AMBER)   # SessionMemory → Redis
arrow(ax, 6.6,  4.25, 5.6,  1.7,  color=C_SLATE)   # Agent → Postgres
arrow(ax, 9.1,  5.5,  9.1,  1.7,  color=C_SLATE)   # tools → Postgres
arrow(ax, 6.6,  4.25, 9.1,  1.7,  color=C_SLATE)   # session summary → Postgres

# ── Latency callout ──────────────────────────────────────────────────────────
lat_box = FancyBboxPatch((3.9, 2.85), 5.4, 1.0,
    boxstyle="round,pad=0.1", linewidth=1.5,
    edgecolor=C_PURPLE, facecolor="#EDE9FE", zorder=5)
ax.add_patch(lat_box)
ax.text(6.6, 3.6, "Target latency: speech-end → first audio < 450 ms",
        ha="center", va="center", fontsize=8.5, fontweight="bold", color=C_PURPLE)
ax.text(6.6, 3.2, "Deepgram endpointing ~310ms · GPT-4o first token ~280ms · ElevenLabs first chunk ~90ms",
        ha="center", va="center", fontsize=7.5, color="#5B21B6")

plt.tight_layout(pad=0.3)
plt.savefig("/home/claude/voice-agent/docs/architecture.png", dpi=160, bbox_inches="tight",
            facecolor=fig.get_facecolor())
print("Saved architecture.png")
