from __future__ import annotations

import os
from pathlib import Path
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = PROJECT_ROOT / "backend"
FRONTEND_DIR = PROJECT_ROOT / "frontend"
UPLOADS_DIR = BACKEND_DIR / "uploads"
SQLITE_DB_PATH = BACKEND_DIR / "campuscare_demo.db"

load_dotenv(PROJECT_ROOT / ".env")


def _env_bool(key: str, default: bool = False) -> bool:
    val = os.getenv(key)
    if val is None or val.strip() == "":
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


def _env_int(key: str, default: int) -> int:
    val = os.getenv(key)
    if val is None or val.strip() == "":
        return default
    try:
        return int(val.strip())
    except ValueError:
        return default


class Settings:
    # Server (honors Render's injected PORT & RENDER_EXTERNAL_URL automatically)
    APP_ENV: str = os.getenv("APP_ENV", "development").strip().lower()
    APP_HOST: str = os.getenv("APP_HOST", "0.0.0.0").strip()
    APP_PORT: int = _env_int("PORT", _env_int("APP_PORT", 8000))
    APP_BASE_URL: str = (
        os.getenv("APP_BASE_URL", "").strip()
        or os.getenv("RENDER_EXTERNAL_URL", "").strip()
        or "http://localhost:8000"
    ).rstrip("/")

    # Security & JWT
    JWT_SECRET_KEY: str = os.getenv(
        "JWT_SECRET_KEY",
        "dev-campuscare-v2-evsu-oc-meso-change-me-in-production-9f8e7d6c",
    ).strip()
    JWT_ALGORITHM: str = os.getenv("JWT_ALGORITHM", "HS256").strip()
    JWT_EXPIRE_MINUTES: int = _env_int("JWT_EXPIRE_MINUTES", 720)
    COOKIE_SECURE: bool = _env_bool(
        "COOKIE_SECURE",
        default=(APP_ENV == "production" or APP_BASE_URL.startswith("https://")),
    )

    # Default MESO Admin (atomic name parts with fallback if legacy ADMIN_DEFAULT_NAME is set)
    ADMIN_DEFAULT_EMAIL: str = os.getenv("ADMIN_DEFAULT_EMAIL", "meso.admin@evsu.edu.ph").strip().lower()
    ADMIN_DEFAULT_PASSWORD: str = os.getenv("ADMIN_DEFAULT_PASSWORD", "Admin@EVSU2026!").strip()
    ADMIN_DEFAULT_FIRST_NAME: str = os.getenv("ADMIN_DEFAULT_FIRST_NAME", "Jude").strip()
    ADMIN_DEFAULT_MIDDLE_NAME: str | None = os.getenv("ADMIN_DEFAULT_MIDDLE_NAME", "I.").strip() or None
    ADMIN_DEFAULT_LAST_NAME: str = os.getenv("ADMIN_DEFAULT_LAST_NAME", "Jabilles").strip()
    ADMIN_DEFAULT_NAME: str = " ".join(
        p for p in (ADMIN_DEFAULT_FIRST_NAME, ADMIN_DEFAULT_MIDDLE_NAME, ADMIN_DEFAULT_LAST_NAME) if p
    )
    ADMIN_ALERT_EMAIL: str = (
        os.getenv("ADMIN_ALERT_EMAIL", "").strip().lower()
        or os.getenv("ADMIN_DEFAULT_EMAIL", "meso.admin@evsu.edu.ph").strip().lower()
    )

    # Supabase PostgreSQL & Storage
    DATABASE_URL: str = os.getenv("DATABASE_URL", "").strip()
    SUPABASE_URL: str = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
    SUPABASE_SERVICE_ROLE_KEY: str = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    SUPABASE_STORAGE_BUCKET: str = os.getenv("SUPABASE_STORAGE_BUCKET", "work-request-photos").strip()

    # Mailjet REST API v3.1 (HTTPS — works reliably on Render & cloud hosts)
    MAILJET_API_KEY: str = os.getenv("MAILJET_API_KEY", "").strip()
    MAILJET_API_SECRET: str = os.getenv("MAILJET_API_SECRET", "").strip()
    MAILJET_FROM_EMAIL: str = os.getenv("MAILJET_FROM_EMAIL", "campuscare@evsu.edu.ph").strip()
    MAILJET_FROM_NAME: str = os.getenv("MAILJET_FROM_NAME", "CampusCare V2 (EVSU-OC MESO)").strip()

    # SMTP Fallback (local development only; Render blocks outbound SMTP)
    SMTP_HOST: str = os.getenv("SMTP_HOST", "").strip()
    SMTP_PORT: int = _env_int("SMTP_PORT", 587)
    SMTP_USERNAME: str = os.getenv("SMTP_USERNAME", "").strip()
    SMTP_PASSWORD: str = os.getenv("SMTP_PASSWORD", "").strip()
    SMTP_FROM_EMAIL: str = os.getenv("SMTP_FROM_EMAIL", "").strip() or os.getenv("SMTP_USERNAME", "").strip()
    SMTP_USE_TLS: bool = _env_bool("SMTP_USE_TLS", True)

    # Android SMS Gateway HTTP API (Cloud Server: https://api.sms-gate.app/3rdparty/v1/messages)
    SMS_GATEWAY_URL: str = os.getenv("SMS_GATEWAY_URL", "").strip()
    SMS_GATEWAY_AUTH_MODE: str = os.getenv("SMS_GATEWAY_AUTH_MODE", "basic").strip().lower()
    SMS_GATEWAY_API_KEY: str = os.getenv("SMS_GATEWAY_API_KEY", "").strip()
    SMS_GATEWAY_API_KEY_HEADER: str = os.getenv("SMS_GATEWAY_API_KEY_HEADER", "X-API-Key").strip()
    SMS_GATEWAY_USERNAME: str = os.getenv("SMS_GATEWAY_USERNAME", "").strip()
    SMS_GATEWAY_PASSWORD: str = os.getenv("SMS_GATEWAY_PASSWORD", "").strip()
    SMS_GATEWAY_PAYLOAD_FORMAT: str = os.getenv("SMS_GATEWAY_PAYLOAD_FORMAT", "standard").strip().lower()
    SMS_GATEWAY_TIMEOUT_SECONDS: int = _env_int("SMS_GATEWAY_TIMEOUT_SECONDS", 15)
    SMS_SIM_NUMBER: int | None = _env_int("SMS_SIM_NUMBER", 2) or None

    @property
    def is_postgres(self) -> bool:
        return self.DATABASE_URL.startswith(("postgres://", "postgresql://"))

    @property
    def uses_supabase_storage(self) -> bool:
        return bool(self.SUPABASE_URL and self.SUPABASE_SERVICE_ROLE_KEY)

    @property
    def is_production(self) -> bool:
        return self.APP_ENV == "production"

    @property
    def email_mode(self) -> str:
        if self.MAILJET_API_KEY and self.MAILJET_API_SECRET:
            return "mailjet"
        if self.SMTP_HOST and self.SMTP_USERNAME and self.SMTP_PASSWORD:
            return "smtp"
        return "simulated"

    @property
    def sms_mode(self) -> str:
        if not self.SMS_GATEWAY_URL:
            return "simulated"
        return "cloud" if "sms-gate.app" in self.SMS_GATEWAY_URL.lower() else "local"


settings = Settings()

# Domain Constants (EVSU-OC MESO Official Work Request Form)
VALID_REQUEST_TYPES = (
    "Electrical",
    "Plumbing",
    "Repair and Maintenance",
    "Others",
)

VALID_STATUSES = (
    "pending",
    "in_progress",
    "on_hold",
    "completed",
    "rejected",
)

VALID_MATERIALS = (
    "Available",
    "Not Available",
    "Not Applicable",
)

VALID_PERSONNEL_STATUSES = (
    "pending_activation",
    "active",
    "inactive",
)

SIGNATORIES = {
    "recommending": {
        "name": "Jude I. Jabilles",
        "title": "Head, MESO",
        "full_title": "Head, Maintenance and Engineering Services Office (MESO)",
    },
    "approved_by": {
        "name": "Dr. Maricel A. Gomez",
        "title": "Campus Director, EVSU-OC",
        "full_title": "Campus Director, EVSU-Ormoc Campus",
    },
}

OTP_LENGTH = 6
OTP_EXPIRE_SECONDS = 300        # 5 minutes
OTP_RESEND_COOLDOWN_SECONDS = 60
OTP_MAX_ATTEMPTS = 3
MAX_PHOTO_BYTES = 10 * 1024 * 1024  # 10 MB
