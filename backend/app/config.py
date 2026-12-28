"""
Meta2bAnalyst - Configuration Settings (Pydantic Settings)
"""
import json
import os
from pathlib import Path
from typing import Annotated, Optional

from pydantic import field_validator
from pydantic_settings import BaseSettings, NoDecode


class Settings(BaseSettings):
    """Application settings."""

    # Project paths
    PROJECT_ROOT: Path = Path(__file__).resolve().parent
    UPLOAD_DIR: Path = Path(os.getenv("UPLOAD_DIR", "./uploads"))
    LOG_DIR: Path = Path("./logs")

    # Database
    DATABASE_URL: str = "sqlite:///./meta2banalyst.db"

    # Redis / Celery
    REDIS_URL: str = "redis://localhost:6379/0"
    CELERY_BROKER_URL: str = "redis://localhost:6379/0"
    CELERY_RESULT_BACKEND: str = "redis://localhost:6379/0"

    # File upload limits
    MAX_FILE_SIZE: int = 100 * 1024 * 1024  # 100MB
    MAX_UPLOAD_FILES: int = 10
    ALLOWED_EXTENSIONS: list[str] = [
        ".csv",
        ".tsv",
        ".txt",
        ".biom",
        ".h5",
        ".shared",
        ".taxonomy",
        ".gz",  # gzipped csv/tsv/txt; pandas decompresses by extension
    ]

    # Application
    DEBUG: bool = False
    ENVIRONMENT: str = "development"

    # Lightweight multi-user auth (app/services/auth.py). AUTH_SECRET signs
    # login tokens — set it in production or tokens die on every restart.
    # ADMIN_USERNAME/ADMIN_PASSWORD seed the first account when the users
    # table is empty; change the password after first login. AUTH_REQUIRED is
    # only disabled by the test suite.
    AUTH_SECRET: Optional[str] = None
    ADMIN_USERNAME: str = "admin"
    ADMIN_PASSWORD: Optional[str] = None
    USER_QUOTA_MB: int = 500
    AUTH_REQUIRED: bool = True
    # Shared credential for the MCP endpoint (/mcp). With accounts on, an MCP
    # client must send `Authorization: Bearer <token>`: a user's own sign-in
    # token (the tools then see and do what that user may) or this value (the
    # tools run as the deployment's administrator — treat it like the admin password).
    MCP_ACCESS_TOKEN: str = ""

    # Built-in classroom test accounts, seeded at startup by
    # ensure_student_accounts(): student01..studentNN with the initial
    # password below. Seeding only fills gaps — accounts that already exist
    # (e.g. someone changed their password) are never touched.
    SEED_STUDENT_ACCOUNTS: bool = True
    STUDENT_ACCOUNT_COUNT: int = 10
    STUDENT_ACCOUNT_PASSWORD: str = "Meta2b-2026"

    # External LLM (OpenAI-compatible API) for app.services.llm_client.
    # Leave the key empty to run KB-only (no external calls).
    #
    # LLM_PROVIDER selects a preset ("kimi", "bigmodel", "deepseek",
    # "openai"; default "kimi" for backwards compatibility). The generic
    # LLM_API_KEY / LLM_BASE_URL / LLM_MODEL variables win over the preset
    # and over the legacy KIMI_* names, so any OpenAI-compatible endpoint
    # can be used without code changes.
    LLM_PROVIDER: str = "kimi"
    LLM_API_KEY: Optional[str] = None
    LLM_BASE_URL: Optional[str] = None
    LLM_MODEL: Optional[str] = None
    # Note: sk-kimi-* keys use the coding gateway (api.kimi.com/coding/v1);
    # legacy sk-* platform keys use api.moonshot.cn/v1.
    KIMI_API_KEY: Optional[str] = None
    KIMI_BASE_URL: str = "https://api.moonshot.cn/v1"
    KIMI_MODEL: str = "moonshot-v1-8k"

    # External "paper agent" MCP servers (Paper2Agent direction B). JSON list,
    # see app/services/mcp_client.py docstring. Empty = channel disabled.
    EXTERNAL_MCP_SERVERS: str = ""

    # CORS (production should be restricted)
    # NoDecode: pydantic-settings would otherwise JSON-decode this list field
    # at the env-source level, before validators run, crashing on a plain
    # comma-separated value (the docker-compose style).
    CORS_ORIGINS: Annotated[list[str], NoDecode] = os.getenv(
        "CORS_ORIGINS",
        "http://localhost,http://localhost:5173,http://localhost:80,http://localhost:3000",
    ).split(",")

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def _split_cors_origins(cls, v):
        # Accept both JSON arrays and comma-separated strings.
        if isinstance(v, str):
            s = v.strip()
            if s.startswith("["):
                return json.loads(s)
            return [o.strip() for o in s.split(",") if o.strip()]
        return v

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"
        case_sensitive = True


# Global settings instance
settings = Settings()

# Ensure directories exist
os.makedirs(settings.UPLOAD_DIR, exist_ok=True)
os.makedirs(settings.LOG_DIR, exist_ok=True)
