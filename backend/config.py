"""
backend/config.py
"""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Twilio
    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    twilio_phone_number: str = ""

    # STT — local Whisper (no API key needed)
    # Options: tiny | base | small | medium
    # base is recommended: decent accuracy, runs on CPU in ~1-2s
    whisper_model: str = "base"

    # LLM — local Ollama (no API key needed)
    # Install: https://ollama.com  then: ollama pull llama3.1
    ollama_base_url: str = "http://localhost:11434/v1"
    ollama_model: str = "llama3.1"

    # Storage
    database_url: str = "postgresql+asyncpg://voiceagent:voiceagent@localhost:5432/clinic_voice"
    redis_url: str = "redis://localhost:6379/0"

    # App
    app_host: str = "0.0.0.0"
    app_port: int = 8000
    log_level: str = "INFO"

    # Features
    barge_in_enabled: bool = False
    campaign_worker_concurrency: int = 4
    session_ttl_seconds: int = 1800
    max_conversation_turns: int = 20




settings = Settings()
