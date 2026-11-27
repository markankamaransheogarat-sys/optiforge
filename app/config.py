"""Application configuration and runtime limits."""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    """Immutable application settings loaded from environment variables."""

    app_name: str = "OptiForge"
    version: str = "1.0.0"
    data_dir: Path = Path(os.getenv("OPTIFORGE_DATA_DIR", "data"))
    db_path: Path = Path(os.getenv("OPTIFORGE_DB_PATH", "data/optiforge.db"))
    neural_weights_path: Path = Path(os.getenv("OPTIFORGE_NEURAL_WEIGHTS", "data/neuro_policy.npz"))
    default_time_limit_sec: float = float(os.getenv("OPTIFORGE_TIME_LIMIT", "4.0"))
    max_time_limit_sec: float = float(os.getenv("OPTIFORGE_MAX_TIME_LIMIT", "30.0"))
    max_workers: int = int(os.getenv("OPTIFORGE_MAX_WORKERS", str(min(4, os.cpu_count() or 2))))
    max_upload_bytes: int = 10 * 1024 * 1024  # 10 MB
    api_token: str = os.getenv("OPTIFORGE_API_TOKEN", "")
    require_auth: bool = os.getenv("OPTIFORGE_REQUIRE_AUTH", "0") == "1"
    session_secret: str = field(
        default_factory=lambda: os.getenv("OPTIFORGE_SESSION_SECRET", secrets.token_hex(24))
    )
    allow_private_urls: bool = os.getenv("OPTIFORGE_ALLOW_PRIVATE_URLS", "0") == "1"
    allowed_sqlite_dir: Path | None = (
        Path(os.environ["OPTIFORGE_ALLOWED_SQLITE_DIR"])
        if os.getenv("OPTIFORGE_ALLOWED_SQLITE_DIR")
        else None
    )
    database_url: str = os.getenv("OPTIFORGE_DATABASE_URL", "")
    sso_trusted_header: str = os.getenv("OPTIFORGE_SSO_HEADER", "")
    sso_default_role: str = os.getenv("OPTIFORGE_SSO_ROLE", "analyst")

    def ensure_dirs(self) -> None:
        """Create required runtime directories if missing."""
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.neural_weights_path.parent.mkdir(parents=True, exist_ok=True)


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
