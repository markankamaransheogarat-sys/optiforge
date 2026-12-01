"""Tests for Control Tower Telegram & Webhook alert dispatch."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.universal.alerts import (
    ControlTowerAlert,
    ControlTowerAlertsResponse,
    dispatch_alerts_notification,
)


def test_dispatch_alerts_unit() -> None:
    resp = ControlTowerAlertsResponse(
        generated_at="2026-12-01T12:00:00Z",
        critical_count=1,
        warning_count=1,
        total_count=2,
        alerts=[
            ControlTowerAlert(
                id="a1",
                severity="critical",
                category="warehouse",
                title="Порча сырья: 15 ед.",
                detail="Потери 45 000 ₽",
                target_sheet="gantt",
                action_label="Открыть",
            ),
            ControlTowerAlert(
                id="a2",
                severity="warning",
                category="production",
                title="Срыв срока",
                detail="Заказ J-2",
                target_sheet="gantt",
                action_label="Сдвинуть",
            ),
        ],
    )
    with patch("app.universal.alerts._post_json") as mock_post:
        out = dispatch_alerts_notification(
            resp,
            workspace_id="plant-1",
            telegram_bot_token="123:ABC",
            telegram_chat_id="-100999",
            webhook_url="https://hooks.example.com/alert",
            only_critical=True,
        )
        assert out.alerts_included == 1
        assert out.telegram_sent is True
        assert out.webhook_sent is True
        assert out.errors == []
        assert mock_post.call_count == 2


def test_dispatch_alerts_endpoint(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path,
        db_path=tmp_path / "test.db",
        neural_weights_path=tmp_path / "weights.npz",
    )
    with TestClient(create_app(settings)) as client:
        r = client.post("/api/alerts/dispatch", json={"only_critical": False})
        assert r.status_code == 200
        data = r.json()
        assert data["workspace_id"] == "default"
        assert "digest_preview" in data
