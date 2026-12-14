from __future__ import annotations

import json
import threading
import time
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

from app.core.config import get_settings


class JobEventBus:
    """Broadcasts live research job progress to Redis Pub/Sub and in-process subscribers for SSE."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._history: dict[str, list[dict[str, Any]]] = defaultdict(list)
        self._redis_client: Any = None
        self._redis_retry_after: float = 0.0

    def _get_redis(self) -> Any:
        settings = get_settings()
        if settings.app_env == "test":
            return None
        if self._redis_client is not None:
            return self._redis_client
        now = time.monotonic()
        if now < self._redis_retry_after:
            return None
        try:
            from app.services.orchestrator.outbox import create_redis_client

            client = create_redis_client(settings.redis_url, timeout=0.3)
            client.ping()
            self._redis_client = client
            self._redis_retry_after = 0.0
            return client
        except Exception:
            self._redis_retry_after = now + 15.0
            return None

    def publish(self, job_id: str, event_type: str, payload: dict[str, Any]) -> None:
        event = {
            "job_id": job_id,
            "event": event_type,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            **payload,
        }
        with self._lock:
            buf = self._history[job_id]
            buf.append(event)
            if len(buf) > 100:
                del buf[: len(buf) - 100]

        client = self._get_redis()
        if client is not None:
            try:
                client.publish(f"job:{job_id}:events", json.dumps(event))
            except Exception:
                try:
                    client.close()
                except Exception:
                    pass
                self._redis_client = None
                self._redis_retry_after = time.monotonic() + 15.0

    def get_history(self, job_id: str) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._history.get(job_id, []))


job_event_bus = JobEventBus()
