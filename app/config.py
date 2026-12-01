"""Application configuration, production safety validation, and runtime limits."""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path


def _parse_csv_list(raw: str, default: tuple[str, ...]) -> tuple[str, ...]:
    items = [item.strip() for item in raw.split(",") if item.strip()]
    return tuple(items) if items else default


@dataclass(frozen=True)
class Settings:
    """Immutable application settings loaded from environment variables."""

    app_name: str = "OptiForge"
    version: str = "1.1.0"
    env_mode: str = field(default_factory=lambda: os.getenv("OPTIFORGE_ENV", "dev").strip().lower())
    data_dir: Path = Path(os.getenv("OPTIFORGE_DATA_DIR", "data"))
    db_path: Path = Path(os.getenv("OPTIFORGE_DB_PATH", "data/optiforge.db"))
    neural_weights_path: Path = Path(os.getenv("OPTIFORGE_NEURAL_WEIGHTS", "data/neuro_policy.npz"))
    default_time_limit_sec: float = float(os.getenv("OPTIFORGE_TIME_LIMIT", "4.0"))
    max_time_limit_sec: float = float(os.getenv("OPTIFORGE_MAX_TIME_LIMIT", "30.0"))
    max_workers: int = int(os.getenv("OPTIFORGE_MAX_WORKERS", str(min(4, os.cpu_count() or 2))))
    max_upload_bytes: int = 10 * 1024 * 1024  # 10 MB
    max_hypercube_cells: int = int(os.getenv("OPTIFORGE_MAX_HYPERCUBE_CELLS", "50000"))
    api_token: str = field(default_factory=lambda: os.getenv("OPTIFORGE_API_TOKEN", ""))
    require_auth: bool = field(
        default_factory=lambda: os.getenv("OPTIFORGE_REQUIRE_AUTH", "0") == "1"
    )
    session_secret: str = field(
        default_factory=lambda: os.getenv("OPTIFORGE_SESSION_SECRET", secrets.token_hex(24))
    )
    session_ttl_sec: int = int(os.getenv("OPTIFORGE_SESSION_TTL_SEC", str(86400 * 7)))
    allow_private_urls: bool = field(
        default_factory=lambda: os.getenv("OPTIFORGE_ALLOW_PRIVATE_URLS", "0") == "1"
    )
    allowed_sqlite_dir: Path | None = field(
        default_factory=lambda: (
            Path(os.environ["OPTIFORGE_ALLOWED_SQLITE_DIR"])
            if os.getenv("OPTIFORGE_ALLOWED_SQLITE_DIR")
            else None
        )
    )
    database_url: str = field(default_factory=lambda: os.getenv("OPTIFORGE_DATABASE_URL", ""))
    redis_url: str = field(default_factory=lambda: os.getenv("OPTIFORGE_REDIS_URL", ""))
    s3_bucket: str = field(default_factory=lambda: os.getenv("OPTIFORGE_S3_BUCKET", ""))
    s3_endpoint_url: str = field(default_factory=lambda: os.getenv("OPTIFORGE_S3_ENDPOINT", ""))
    s3_access_key: str = field(default_factory=lambda: os.getenv("OPTIFORGE_S3_ACCESS_KEY", ""))
    s3_secret_key: str = field(default_factory=lambda: os.getenv("OPTIFORGE_S3_SECRET_KEY", ""))
    s3_region: str = field(default_factory=lambda: os.getenv("OPTIFORGE_S3_REGION", "us-east-1"))
    sso_trusted_header: str = field(default_factory=lambda: os.getenv("OPTIFORGE_SSO_HEADER", ""))
    sso_default_role: str = field(
        default_factory=lambda: os.getenv("OPTIFORGE_SSO_ROLE", "analyst")
    )
    telegram_bot_token: str = field(
        default_factory=lambda: os.getenv("OPTIFORGE_TELEGRAM_BOT_TOKEN", "")
    )
    telegram_chat_id: str = field(
        default_factory=lambda: os.getenv("OPTIFORGE_TELEGRAM_CHAT_ID", "")
    )
    alert_webhook_url: str = field(
        default_factory=lambda: os.getenv("OPTIFORGE_ALERT_WEBHOOK_URL", "")
    )
    cors_origins: tuple[str, ...] = field(
        default_factory=lambda: _parse_csv_list(
            os.getenv("OPTIFORGE_CORS_ORIGINS", "*"),
            ("*",),
        )
    )
    rate_limit_rpm: int = field(
        default_factory=lambda: int(os.getenv("OPTIFORGE_RATE_LIMIT_RPM", "300"))
    )
    login_rate_limit_rpm: int = field(
        default_factory=lambda: int(os.getenv("OPTIFORGE_LOGIN_RATE_LIMIT_RPM", "20"))
    )
    scheduler_enabled: bool = field(
        default_factory=lambda: os.getenv("OPTIFORGE_SCHEDULER_ENABLED", "1") == "1"
    )
    scheduler_poll_sec: float = field(
        default_factory=lambda: float(os.getenv("OPTIFORGE_SCHEDULER_POLL_SEC", "30.0"))
    )
    allow_insecure_prod: bool = field(
        default_factory=lambda: os.getenv("OPTIFORGE_ALLOW_INSECURE_PROD", "0") == "1"
    )

    def ensure_dirs(self) -> None:
        """Create required runtime directories if missing."""
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.neural_weights_path.parent.mkdir(parents=True, exist_ok=True)
        (self.data_dir / "artifacts").mkdir(parents=True, exist_ok=True)

    def validate_production_safety(self) -> None:
        """Fail fast in production mode when weak secrets or unsafe auth defaults are active."""
        if self.env_mode not in ("prod", "production") or self.allow_insecure_prod:
            return
        env_secret = os.getenv("OPTIFORGE_SESSION_SECRET", "").strip()
        weak_tokens = {
            "",
            "change-this-session-secret-in-prod",
            "dev-secret",
            "secret",
        }
        effective_secret = env_secret or self.session_secret.strip()
        if not env_secret or effective_secret in weak_tokens or len(effective_secret) < 24:
            raise RuntimeError(
                "OPTIFORGE_ENV=prod требует заданный стойкий OPTIFORGE_SESSION_SECRET (>= 24 символов)"
            )
        if not self.require_auth and not self.api_token:
            raise RuntimeError(
                "OPTIFORGE_ENV=prod требует включенную авторизацию (OPTIFORGE_REQUIRE_AUTH=1 или OPTIFORGE_API_TOKEN)"
            )
        if "*" in self.cors_origins:
            raise RuntimeError(
                "OPTIFORGE_ENV=prod запрещает wildcard OPTIFORGE_CORS_ORIGINS='*'; укажите конкретные домены"
            )


def get_settings() -> Settings:
    """Build settings instance anchored to project or environment path."""
    base = Path(__file__).resolve().parent.parent
    data_dir = Path(os.getenv("OPTIFORGE_DATA_DIR", str(base / "data")))
    db_path = Path(os.getenv("OPTIFORGE_DB_PATH", str(data_dir / "optiforge.db")))
    weights_path = Path(os.getenv("OPTIFORGE_NEURAL_WEIGHTS", str(data_dir / "neuro_policy.npz")))
    settings = Settings(
        data_dir=data_dir,
        db_path=db_path,
        neural_weights_path=weights_path,
    )
    settings.ensure_dirs()
    return settings
