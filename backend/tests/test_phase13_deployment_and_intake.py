from __future__ import annotations

from pathlib import Path

from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.api.v1.health import _collect_queue_diagnostics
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


def test_local_eager_mode_healthy_and_render_uses_redis(monkeypatch) -> None:
    monkeypatch.setenv("CELERY_TASK_ALWAYS_EAGER", "true")
    get_settings.cache_clear()
    monkeypatch.setattr("app.api.v1.health.check_database_readiness", lambda: {"ok": False, "direct_configured": False, "error": "test"})
    diag = _collect_queue_diagnostics(SimpleNamespace())
    assert diag["queue_healthy"] is True
    assert diag["worker"]["ok"] is True
    assert diag["worker"]["detail"] == "Eager mode"
    assert diag["broker"]["ok"] is True

    root = Path(__file__).resolve().parents[2]
    render_text = (root / "render.yaml").read_text(encoding="utf-8")
    assert "ve-lead-research-redis" in render_text
    assert "ve-lead-research-worker" in render_text
    assert 'value: "false"' in render_text
    monkeypatch.setenv("CELERY_TASK_ALWAYS_EAGER", "false")
    get_settings.cache_clear()
