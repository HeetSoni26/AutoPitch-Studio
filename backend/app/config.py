from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_env: str = "local"

    # Database – defaults to SQLite so no Postgres needed for dev
    database_url: str = "sqlite:///./autopitch.db"

    # Task queue
    redis_url: str = "redis://localhost:6379/0"

    # Storage – local filesystem path served via FastAPI StaticFiles
    storage_root: str = "./autopitch-artifacts"
    storage_base_url: str = "http://localhost:8000/api/files"

    # PPTX Node microservice
    pptx_service_url: str = "http://localhost:4100"

    # ComfyUI (local GPU worker)
    comfyui_url: str = "http://localhost:8188"

    # LLM provider: "ollama" | "groq" | "stub"
    llm_provider: str = "ollama"
    ollama_url: str = "http://localhost:11434"
    ollama_model: str = "llama3"
    groq_api_key: str = ""  # free tier – https://console.groq.com
    groq_model: str = "llama-3.3-70b-versatile"

    # Whisper STT – model size: tiny | base | small | medium | large
    whisper_model: str = "base"

    # TTS provider: "coqui" | "pyttsx3" | "stub"
    tts_provider: str = "pyttsx3"
    coqui_model: str = "tts_models/en/ljspeech/tacotron2-DDC"

    # S3 (optional – leave blank to use local storage)
    s3_bucket: str = ""
    s3_region: str = "us-east-1"
    aws_access_key_id: str = ""
    aws_secret_access_key: str = ""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


@lru_cache
def get_settings() -> Settings:
    return Settings()
