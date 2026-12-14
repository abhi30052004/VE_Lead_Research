from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import app


def test_docker_compose_has_no_postgres_and_enforces_isolation_and_healthchecks() -> None:
    root = Path(__file__).resolve().parents[2]
    compose_text = (root / "docker-compose.yml").read_text(encoding="utf-8")
    assert "postgres:" not in compose_text.lower()
    assert "postgresql" not in compose_text.lower()
    for required in ("redis:", "api:", "worker:", "frontend:", "ollama:", "searxng:", "healthcheck:", "restart: unless-stopped", "backend_net:", "frontend_net:", "-c 2"):
        assert required in compose_text


def test_health_and_db_usage_routes_and_crm_disabled_by_default() -> None:
    route_paths = {r.path for r in app.routes}
    assert "/api/v1/health/live" in route_paths
    assert "/api/v1/health/ready" in route_paths
    assert "/api/v1/health/queue" in route_paths
    assert "/api/v1/health/db-usage" in route_paths
    assert "/api/v1/leads" in route_paths
    assert "/api/v1/leads/import" in route_paths
    assert "/api/v1/webhooks/leads" in route_paths

    client = TestClient(app)
    live = client.get("/api/v1/health/live")
    assert live.status_code == 200
    assert live.json()["data"]["status"] == "alive"

    settings = get_settings()
    assert settings.crm_auto_push_low_risk is False
