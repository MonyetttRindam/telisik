from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # App
    app_name: str = "Telisik API"
    app_env: Literal["development", "staging", "production"] = "development"
    cors_origins: str = "http://localhost:3000"

    # Database
    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/telisik"
    db_use_pgbouncer: bool = False

    # Security / JWT
    jwt_secret_key: str = "dev-insecure-secret-change-in-production"
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 1440

    # Storage
    storage_provider: Literal["local", "supabase"] = "local"
    local_storage_dir: str = "./local_storage"
    supabase_url: str = ""
    supabase_service_role_key: str = ""
    supabase_storage_bucket: str = "telisik-files"

    # LLM Multi-Provider
    llm_provider: Literal["gemini", "groq", "openrouter"] = "gemini"
    llm_model: str = "gemini-3.5-flash-lite"
    gemini_api_key: str = ""
    groq_api_key: str = ""
    openrouter_api_key: str = ""

    # Sandbox
    sandbox_provider: Literal["e2b", "local"] = "e2b"
    sandbox_timeout_seconds: int = Field(default=30, ge=5, le=120)
    e2b_api_key: str = ""

    # System Limits (sesuai Dokumen Desain)
    max_upload_mb: int = Field(default=20, ge=1, le=100)
    max_code_retries: int = Field(default=3, ge=1, le=5)

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def async_database_url(self) -> str:
        """Normalisasi URL PostgreSQL dari Supabase/Railway agar selalu memakai driver asyncpg."""
        url = self.database_url.strip()
        if url.startswith("postgres://"):
            return url.replace("postgres://", "postgresql+asyncpg://", 1)
        if url.startswith("postgresql://") and "+asyncpg" not in url:
            return url.replace("postgresql://", "postgresql+asyncpg://", 1)
        return url

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    def is_llm_configured(self) -> bool:
        key_map = {
            "gemini": self.gemini_api_key,
            "groq": self.groq_api_key,
            "openrouter": self.openrouter_api_key,
        }
        return bool(key_map.get(self.llm_provider, "").strip())

    def is_sandbox_configured(self) -> bool:
        if self.sandbox_provider == "local":
            return True
        return bool(self.e2b_api_key.strip())


@lru_cache
def get_settings() -> Settings:
    return Settings()
