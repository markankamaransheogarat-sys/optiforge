"""Unified Object Storage (AWS S3 / MinIO compatible + Local Filesystem fallback)."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from app.config import Settings

logger = logging.getLogger("optiforge.object_store")


class ObjectStore:
    """Stateless artifact store for ML weights, Excel exports, and Board Pack PDFs."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.local_root = settings.data_dir / "artifacts"
        self.local_root.mkdir(parents=True, exist_ok=True)
        self.bucket = settings.s3_bucket.strip()
        self.endpoint_url = settings.s3_endpoint_url.strip() or None
        self._s3_client: Any = None
        self.backend_name = "local"

        if self.bucket:
            try:
                import boto3
                from botocore.config import Config

                kwargs: dict[str, Any] = {
                    "region_name": settings.s3_region or "us-east-1",
                    "config": Config(
                        connect_timeout=4, read_timeout=10, retries={"max_attempts": 2}
                    ),
                }
                if self.endpoint_url:
                    kwargs["endpoint_url"] = self.endpoint_url
                if settings.s3_access_key and settings.s3_secret_key:
                    kwargs["aws_access_key_id"] = settings.s3_access_key
                    kwargs["aws_secret_access_key"] = settings.s3_secret_key
                self._s3_client = boto3.client("s3", **kwargs)
                self.backend_name = "s3"
            except Exception as exc:
                logger.warning("S3 initialization failed, falling back to local artifacts: %s", exc)
                self._s3_client = None
                self.backend_name = "local"

    def _safe_local_path(self, key: str) -> Path:
        clean = key.lstrip("/").replace("..", "_")
        target = (self.local_root / clean).resolve()
        if not str(target).startswith(str(self.local_root.resolve())):
            raise ValueError(f"Unsafe artifact key: {key}")
        target.parent.mkdir(parents=True, exist_ok=True)
        return target

    def put_bytes(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str = "application/octet-stream",
    ) -> str:
        """Persist binary artifact to S3 (when configured) and local mirror."""
        local_path = self._safe_local_path(key)
        local_path.write_bytes(data)
        if self._s3_client is not None:
            self._s3_client.put_object(
                Bucket=self.bucket,
                Key=key.lstrip("/"),
                Body=data,
                ContentType=content_type,
            )
            return "s3"
        return "local"

    def get_bytes(self, key: str) -> bytes | None:
        """Fetch binary artifact from local cache or S3 bucket."""
        local_path = self._safe_local_path(key)
        if local_path.is_file():
            return local_path.read_bytes()
        if self._s3_client is not None:
            try:
                obj = self._s3_client.get_object(Bucket=self.bucket, Key=key.lstrip("/"))
                payload = obj["Body"].read()
                local_path.write_bytes(payload)
                return payload
            except Exception:
                return None
        return None

    def list_keys(self, prefix: str = "") -> list[dict[str, Any]]:
        """List stored artifacts with sizes."""
        clean_prefix = prefix.lstrip("/")
        if self._s3_client is not None:
            try:
                resp = self._s3_client.list_objects_v2(Bucket=self.bucket, Prefix=clean_prefix)
                return [
                    {
                        "key": str(it["Key"]),
                        "size_bytes": int(it["Size"]),
                        "backend": "s3",
                    }
                    for it in resp.get("Contents", [])
                ]
            except Exception as exc:
                logger.warning(
                    "S3 list_objects_v2 failed, falling back to local artifacts: %s", exc
                )
        items: list[dict[str, Any]] = []
        for p in sorted(self.local_root.rglob("*")):
            if p.is_file():
                rel = str(p.relative_to(self.local_root))
                if rel.startswith(clean_prefix):
                    items.append(
                        {
                            "key": rel,
                            "size_bytes": p.stat().st_size,
                            "backend": "local",
                        }
                    )
        return items

    def sync_file_up(
        self, file_path: Path, key: str, *, content_type: str = "application/octet-stream"
    ) -> bool:
        """Upload an existing local file (e.g. neuro_policy.npz) to ObjectStore."""
        if not file_path.is_file():
            return False
        self.put_bytes(key, file_path.read_bytes(), content_type=content_type)
        return True

    def restore_file_if_missing(self, file_path: Path, key: str) -> bool:
        """Hydrate a missing local file from ObjectStore on stateless startup."""
        if file_path.is_file():
            return True
        data = self.get_bytes(key)
        if data is None:
            return False
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_bytes(data)
        return True

    def status(self) -> dict[str, Any]:
        """Return diagnostic telemetry for configured ObjectStore backend."""
        return {
            "backend": self.backend_name,
            "s3_enabled": self.backend_name == "s3",
            "bucket": self.bucket or None,
            "endpoint_url": self.endpoint_url,
            "local_dir": str(self.local_root),
            "artifact_count": len(self.list_keys()),
        }
